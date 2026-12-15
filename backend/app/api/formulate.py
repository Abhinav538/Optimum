"""``POST /api/formulate``: English description -> model IR, streamed as NDJSON events."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import math
from collections.abc import AsyncIterator
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from app.api.ratelimit import LLMRateLimiter, client_ip
from app.config import Settings, get_settings
from app.ir.validate import Limits
from app.llm.client import LLMClient, get_llm_client
from app.llm.formulate import (
    ErrorEvent,
    Event,
    formulate_live,
    plan_formulation,
    replay_gold,
    replay_recording,
)

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api")

SettingsDep = Annotated[Settings, Depends(get_settings)]


def llm_client(settings: SettingsDep) -> LLMClient | None:
    return get_llm_client(settings)


LLMClientDep = Annotated[LLMClient | None, Depends(llm_client)]


class FormulateRequest(BaseModel):
    prompt: str = Field(max_length=20_000)  # the configured limit is checked below
    use_recordings: bool = True


HEARTBEAT_S = 10.0  # proxies close idle connections; Claude can think for a while


class PingEvent(BaseModel):
    type: Literal["ping"] = "ping"


async def with_heartbeat(
    events: AsyncIterator[Event], every_s: float = HEARTBEAT_S
) -> AsyncIterator[Event | PingEvent]:
    """Pass events through, adding a ping whenever nothing was sent for ``every_s`` seconds."""
    queue: asyncio.Queue[Event | BaseException | None] = asyncio.Queue()

    async def pump() -> None:
        try:
            async for event in events:
                await queue.put(event)
        except Exception as exc:
            await queue.put(exc)
        finally:
            await queue.put(None)

    task = asyncio.create_task(pump())
    try:
        while True:
            try:
                item = await asyncio.wait_for(queue.get(), timeout=every_s)
            except TimeoutError:
                yield PingEvent()
                continue
            if item is None:
                return
            if isinstance(item, BaseException):
                raise item
            yield item
    finally:  # the client went away (or we are done): stop the producer and its API stream
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


async def _ndjson(events: AsyncIterator[Event]) -> AsyncIterator[bytes]:
    try:
        async for event in with_heartbeat(events):
            yield (event.model_dump_json() + "\n").encode()
    except Exception:
        log.exception("Formulation failed")
        failure = ErrorEvent(
            code="internal", message="Something went wrong while formulating. Try again."
        )
        yield (failure.model_dump_json() + "\n").encode()


@router.post("/formulate", response_model=None)
async def formulate(
    req: FormulateRequest, request: Request, settings: SettingsDep, client: LLMClientDep
) -> StreamingResponse | JSONResponse:
    prompt = req.prompt.strip()
    if not prompt:
        raise HTTPException(status_code=422, detail="Describe a problem first.")
    if len(prompt) > settings.max_prompt_chars:
        raise HTTPException(
            status_code=422,
            detail=f"The description is {len(prompt):,} characters long; the limit is "
            f"{settings.max_prompt_chars:,}.",
        )
    limits = Limits(max_variables=settings.max_variables, max_constraints=settings.max_constraints)
    plan = plan_formulation(prompt, settings, client, use_recordings=req.use_recordings)
    delay_s = settings.replay_step_delay_ms / 1000

    events: AsyncIterator[Event]
    if plan.kind == "unavailable":
        raise HTTPException(status_code=503, detail=plan.reason)
    if plan.kind == "recorded" and plan.recording is not None:
        events = replay_recording(plan.recording, prompt, limits=limits, delay_s=delay_s)
    elif plan.kind == "gold" and plan.problem is not None:
        events = replay_gold(plan.problem, prompt, limits=limits, delay_s=delay_s)
    else:
        assert client is not None
        limiter: LLMRateLimiter = request.app.state.llm_limiter
        decision = limiter.check(client_ip(request, trust_proxy=settings.trust_proxy_headers))
        if not decision.allowed:
            return JSONResponse(
                status_code=429,
                content={"detail": decision.message},
                headers={"Retry-After": str(math.ceil(decision.retry_after))},
            )
        events = formulate_live(prompt, client=client, settings=settings, limits=limits)

    return StreamingResponse(
        _ndjson(events),
        media_type="application/x-ndjson",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )
