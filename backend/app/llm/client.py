"""The one module that talks to the Anthropic API.

Client construction, request parameters, streaming, stop reasons, refusal fallback and
the translation of API errors into messages a user can act on all live here. The rest
of the app sees :class:`LLMClient` (a small protocol that tests replace with a fake),
:class:`LLMReply` and :class:`LLMError`.
"""

from __future__ import annotations

import logging
import time
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

import anthropic

from app.config import Settings

log = logging.getLogger(__name__)

# Server-side refusal fallback (beta). If the model declines a request, the API re-runs it on
# the fallback model Anthropic recommends for that refusal category, within the same call.
FALLBACK_BETA = "server-side-fallback-2026-07-01"

_USAGE_FIELDS = (
    "input_tokens",
    "output_tokens",
    "cache_creation_input_tokens",
    "cache_read_input_tokens",
)


class LLMError(Exception):
    """A failure explained in words a user can act on. ``code`` is stable for the UI."""

    def __init__(self, code: str, message: str, *, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retry_after = retry_after


@dataclass
class LLMReply:
    text: str  # the answer (JSON text for structured requests)
    content: list[Any]  # every content block, sent back unchanged in a follow-up turn
    model: str  # the model that wrote the answer (the fallback model if one took over)
    stop_reason: str | None
    usage: dict[str, int] = field(default_factory=dict)
    request_id: str | None = None


@dataclass(frozen=True)
class TextProgress:
    """The answer text streamed so far."""

    snapshot: str


class LLMClient(Protocol):
    model: str

    def stream_json(
        self,
        *,
        system: str,
        messages: Sequence[dict[str, Any]],
        schema: dict[str, Any],
        effort: str,
        max_tokens: int,
        deadline: float | None = None,
    ) -> AsyncIterator[TextProgress | LLMReply]:
        """Stream a structured answer: TextProgress items while it is written, then the reply."""
        ...


class ClaudeClient:
    """Anthropic SDK wrapper used by the formulation and explanation endpoints."""

    def __init__(self, settings: Settings, *, sdk: anthropic.AsyncAnthropic | None = None) -> None:
        key = settings.anthropic_api_key.get_secret_value() if settings.anthropic_api_key else None
        self.model = settings.anthropic_model
        self.fallbacks = settings.anthropic_fallbacks
        self._sdk = sdk or anthropic.AsyncAnthropic(
            api_key=key, timeout=settings.anthropic_timeout_s, max_retries=2
        )

    def _params(
        self,
        *,
        system: str,
        messages: Sequence[dict[str, Any]],
        max_tokens: int,
        output_config: dict[str, Any],
    ) -> dict[str, Any]:
        params: dict[str, Any] = {
            "model": self.model,
            "max_tokens": max_tokens,
            # The system prompt is identical for every request: cache it.
            "system": [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            "messages": list(messages),
            "thinking": {"type": "adaptive"},
            "output_config": output_config,
        }
        if self.fallbacks:
            params["betas"] = [FALLBACK_BETA]
            params["fallbacks"] = "default"
        return params

    async def stream_json(
        self,
        *,
        system: str,
        messages: Sequence[dict[str, Any]],
        schema: dict[str, Any],
        effort: str,
        max_tokens: int,
        deadline: float | None = None,
    ) -> AsyncIterator[TextProgress | LLMReply]:
        params = self._params(
            system=system,
            messages=messages,
            max_tokens=max_tokens,
            output_config={"effort": effort, "format": {"type": "json_schema", "schema": schema}},
        )
        try:
            async with self._sdk.beta.messages.stream(**params) as stream:
                async for event in stream:
                    if event.type == "text":
                        yield TextProgress(event.snapshot)
                    if deadline is not None and time.monotonic() > deadline:
                        raise LLMError(
                            "timeout", "The AI took too long to answer. Try a shorter description."
                        )
                message = await stream.get_final_message()
        except anthropic.APIError as exc:
            raise translate_error(exc, self.model) from exc
        yield to_reply(message)


def to_reply(message: Any) -> LLMReply:
    """Check the stop reason and extract the answer text from a final message."""
    request_id = getattr(message, "_request_id", None)
    if message.stop_reason == "refusal":
        details = getattr(message, "stop_details", None)
        log.warning(
            "Claude declined the request (category=%s, request_id=%s)",
            getattr(details, "category", None),
            request_id,
        )
        raise LLMError(
            "refusal",
            "The AI declined to formulate this description. Try describing it as a planning, "
            "allocation or scheduling decision.",
        )
    if message.stop_reason == "max_tokens":
        raise LLMError(
            "truncated",
            "The model was too large to write out in one response. Try a smaller problem.",
        )
    blocks = list(message.content)
    # After a server-side fallback, only the text after the last hand-over belongs to the answer.
    start = max((i + 1 for i, b in enumerate(blocks) if b.type == "fallback"), default=0)
    text = "".join(b.text for b in blocks[start:] if b.type == "text")
    usage = {f: v for f in _USAGE_FIELDS if isinstance(v := getattr(message.usage, f, None), int)}
    return LLMReply(
        text=text,
        content=blocks,
        model=message.model,
        stop_reason=message.stop_reason,
        usage=usage,
        request_id=request_id,
    )


def translate_error(exc: anthropic.APIError, model: str) -> LLMError:
    """Map SDK exceptions to messages a user can act on (the SDK already retried twice)."""
    request_id = getattr(exc, "request_id", None)
    log.warning(
        "Anthropic API error %s (model=%s, request_id=%s): %s",
        type(exc).__name__,
        model,
        request_id,
        exc,
    )
    if isinstance(exc, anthropic.APITimeoutError):
        return LLMError("timeout", "The request to the AI service timed out. Try again.")
    if isinstance(exc, anthropic.APIConnectionError):
        return LLMError(
            "connection", "The server couldn't reach the Anthropic API. Check its network."
        )
    if isinstance(exc, anthropic.AuthenticationError):
        return LLMError(
            "auth",
            "The Anthropic API rejected the API key. Check ANTHROPIC_API_KEY in backend/.env.",
        )
    if isinstance(exc, anthropic.PermissionDeniedError):
        return LLMError(
            "permission",
            "This API key is not allowed to use the model set in ANTHROPIC_MODEL (backend/.env).",
        )
    if isinstance(exc, anthropic.NotFoundError):
        return LLMError(
            "model_not_found",
            "The model set in ANTHROPIC_MODEL (backend/.env) was not found.",
        )
    if isinstance(exc, anthropic.RateLimitError):
        retry = exc.response.headers.get("retry-after")
        return LLMError(
            "upstream_rate_limited",
            "The Anthropic API rate limit was reached. Try again in a minute.",
            retry_after=float(retry) if retry and retry.replace(".", "", 1).isdigit() else None,
        )
    status = getattr(exc, "status_code", None)
    if isinstance(exc, anthropic.OverloadedError | anthropic.ServiceUnavailableError) or (
        getattr(exc, "type", None) == "overloaded_error"
    ):
        return LLMError(
            "overloaded", "The AI service is temporarily overloaded. Try again in a moment."
        )
    if isinstance(exc, anthropic.BadRequestError):
        detail = (getattr(exc, "api_message", None) or str(exc))[:300]
        return LLMError("bad_request", f"The Anthropic API rejected the request: {detail}")
    return LLMError(
        "api_error",
        f"The Anthropic API returned an error{f' ({status})' if status else ''}. Try again.",
    )


_clients: dict[tuple[Any, ...], ClaudeClient] = {}


def get_llm_client(settings: Settings) -> LLMClient | None:
    """A shared client for these settings, or None when no API key is configured."""
    if not settings.llm_configured or settings.demo_mode:
        return None
    key = (
        settings.anthropic_api_key,
        settings.anthropic_model,
        settings.anthropic_timeout_s,
        settings.anthropic_fallbacks,
    )
    if key not in _clients:
        _clients.clear()
        _clients[key] = ClaudeClient(settings)
    return _clients[key]
