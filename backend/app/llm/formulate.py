"""English description -> validated model IR, streamed as progress events.

Flow for a live request::

    Claude (structured output) --> answer -> IR --> deterministic validation
          ^                                         |
          +----- one repair turn with the errors ---+   (only if there are blocking errors)

The answer is never executed. Validation decides whether it is usable; numbers the
description does not give are turned into questions for the user (``needs_input``),
and any value Claude put in for such a number is removed before anyone sees it.

Events (one JSON object per line on the wire):

* ``status``  - a progress step: read, data, variables, constraints, validate;
* ``result``  - the IR, its validation report and where it came from;
* ``error``   - why no model could be produced (the stream ends after it).
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from collections import Counter
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.benchmarks.registry import BenchmarkProblem, find_problem_by_prompt
from app.config import Settings
from app.ir.issues import Issue, error
from app.ir.validate import Limits, ValidationReport, analyze_ir
from app.llm.client import LLMClient, LLMError, LLMReply, TextProgress
from app.llm.prompts import load_prompt
from app.llm.replay import Recording, find_recording
from app.llm.schema import formulation_schema, to_ir

Step = Literal["read", "data", "variables", "constraints", "validate"]

STEP_LABELS: dict[str, str] = {
    "read": "Reading the problem",
    "data": "Collecting the data",
    "variables": "Defining variables",
    "constraints": "Building constraints",
    "validate": "Validating",
}

# Keys of the IR in the order structured outputs write them; seeing one means Claude has
# reached that part of the model.
_MARKERS: tuple[tuple[Step, re.Pattern[str]], ...] = (
    ("data", re.compile(r'"sets"\s*:')),
    ("variables", re.compile(r'"variables"\s*:')),
    ("constraints", re.compile(r'"constraints"\s*:')),
)
_MARKER_OVERLAP = 24  # a key may arrive split across two text deltas


# ---------------------------------------------------------------------------------- events


class FormulationSource(BaseModel):
    kind: Literal["live", "recorded", "gold"]  # live: formulated by the model just now
    model: str | None = None  # the model that wrote it
    attempts: int = 0  # 2 when the first answer failed validation and was repaired
    elapsed_ms: float | None = None
    recorded_at: str | None = None
    usage: dict[str, int] = Field(default_factory=dict)
    example_id: str | None = None


class StatusEvent(BaseModel):
    type: Literal["status"] = "status"
    step: Step
    label: str


class ResultEvent(BaseModel):
    type: Literal["result"] = "result"
    ir: dict[str, Any]
    validation: ValidationReport
    source: FormulationSource
    notes: list[str] = Field(default_factory=list)
    repaired_issues: list[Issue] = Field(default_factory=list)
    # Claude's final answer as returned (kept for recordings, not sent to the browser).
    answer: dict[str, Any] | None = Field(default=None, exclude=True)


class ErrorEvent(BaseModel):
    type: Literal["error"] = "error"
    code: str
    message: str


Event = StatusEvent | ResultEvent | ErrorEvent


def status(step: Step, label: str | None = None) -> StatusEvent:
    return StatusEvent(step=step, label=label or STEP_LABELS[step])


# ------------------------------------------------------------------------------ planning


@dataclass(frozen=True)
class Plan:
    kind: Literal["recorded", "gold", "live", "unavailable"]
    recording: Recording | None = None
    problem: BenchmarkProblem | None = None
    reason: str = ""


def plan_formulation(
    prompt: str, settings: Settings, client: LLMClient | None, *, use_recordings: bool = True
) -> Plan:
    """Decide where the model will come from, before any streaming starts."""
    if use_recordings and (recording := find_recording(prompt)) is not None:
        return Plan("recorded", recording=recording)
    if client is not None:
        return Plan("live")
    if (problem := find_problem_by_prompt(prompt)) is not None:
        return Plan("gold", problem=problem)
    if settings.demo_mode:
        reason = (
            "Demo mode only formulates the example prompts. Pick an example, or run the backend "
            "with an Anthropic API key and DEMO_MODE=false to formulate your own."
        )
    else:
        reason = (
            "No Anthropic API key is configured, so only the example prompts work. Add "
            "ANTHROPIC_API_KEY to backend/.env and restart the backend."
        )
    return Plan("unavailable", reason=reason)


# ---------------------------------------------------------------------------- evaluation


@dataclass
class Evaluation:
    kind: Literal["model", "cannot_formulate"]
    message: str = ""
    ir: dict[str, Any] | None = None
    report: ValidationReport = field(default_factory=lambda: ValidationReport(ok=False, issues=[]))
    notes: list[str] = field(default_factory=list)
    answer: dict[str, Any] | None = None


def _fmt(value: Any) -> str:
    return f"{value:g}" if isinstance(value, int | float) else str(value)


def strip_invented_values(model: dict[str, Any]) -> list[str]:
    """Rule 1, enforced in code: a number flagged as missing must not have a value.

    Returns a note for every value that had to be removed.
    """
    notes: list[str] = []
    params = {p.get("name"): p for p in model.get("parameters") or [] if isinstance(p, dict)}
    for item in model.get("missing_info") or []:
        if not isinstance(item, dict):
            continue
        param = params.get(item.get("param"))
        if param is None:
            continue
        label = param.get("label") or param.get("name")
        key = [str(k) for k in item.get("key") or []]
        if not param.get("index_sets"):
            if param.get("value") is not None:
                notes.append(
                    f"The AI suggested {_fmt(param['value'])} for “{label}”, which the description "
                    "does not give; it was removed so you can enter the real number."
                )
                param["value"] = None
                param["source_text"] = None
        elif key:
            entries = param.get("entries") or []
            kept = [
                e
                for e in entries
                if not (isinstance(e, dict) and [str(k) for k in e.get("key") or []] == key)
            ]
            if len(kept) != len(entries):
                notes.append(
                    f"The AI suggested a value for “{label}” ({', '.join(key)}), which the "
                    "description does not give; it was removed so you can enter the real number."
                )
                param["entries"] = kept
    return notes


def evaluate_answer(text: str, prompt: str, limits: Limits) -> Evaluation:
    """Parse Claude's answer and validate the model against the description."""
    try:
        answer = json.loads(text)
    except json.JSONDecodeError as exc:
        report = ValidationReport(
            ok=False, issues=[error("SCHEMA", f"The answer is not valid JSON ({exc.msg}).")]
        )
        return Evaluation("model", report=report)
    if not isinstance(answer, dict):
        report = ValidationReport(
            ok=False, issues=[error("SCHEMA", "The answer must be a JSON object.")]
        )
        return Evaluation("model", report=report)
    if str(answer.get("kind", "")).lower() == "cannot_formulate":
        return Evaluation("cannot_formulate", message=str(answer.get("message") or ""))
    model = answer.get("model")
    if not isinstance(model, dict):
        report = ValidationReport(
            ok=False, issues=[error("SCHEMA", "The answer has no model.", "/model")]
        )
        return Evaluation("model", report=report, answer=answer)
    ir = to_ir(model)
    notes = strip_invented_values(ir)
    report, _ = analyze_ir(ir, source_text=prompt, limits=limits)
    return Evaluation("model", ir=ir, report=report, notes=notes, answer=answer)


def user_message(prompt: str) -> str:
    return f"<description>\n{prompt}\n</description>"


def repair_message(report: ValidationReport) -> str:
    """The follow-up turn after a failed validation: the issues, stated precisely."""

    def line(issue: Issue) -> str:
        where = f" at {issue.path}" if issue.path else ""
        span = f" (characters {issue.start}-{issue.end})" if issue.start is not None else ""
        hint = f" Hint: {issue.hint}" if issue.hint else ""
        return f"- [{issue.code}]{where}{span}: {issue.message}{hint}"

    errors = report.blocking_errors
    others = [i for i in report.issues if i.severity != "error" and i.code != "USER_PROVIDED"]
    parts = [
        "The validator rejected this model. Fix every error below and return the complete "
        "corrected answer in the same format.",
        "",
        "Errors:",
        *(line(i) for i in errors),
    ]
    if others:
        parts += [
            "",
            "Also fix these warnings if they point to a mistake:",
            *(line(i) for i in others),
        ]
    parts += [
        "",
        "Keep everything that was correct. Use only numbers stated in the description; a number "
        "it does not give stays null and goes in missing_info.",
    ]
    return "\n".join(parts)


class ProgressTracker:
    """Turns the streamed JSON text into progress steps (data -> variables -> constraints)."""

    def __init__(self) -> None:
        self._next = 0
        self._pos = 0
        self._length = 0

    def update(self, snapshot: str) -> list[Step]:
        if len(snapshot) < self._length:  # a new text block started (fallback model took over)
            self._pos = 0
        self._length = len(snapshot)
        reached: list[Step] = []
        while self._next < len(_MARKERS):
            step, pattern = _MARKERS[self._next]
            match = pattern.search(snapshot, self._pos)
            if match is None:
                self._pos = max(self._pos, len(snapshot) - _MARKER_OVERLAP)
                break
            reached.append(step)
            self._next += 1
            self._pos = match.end()
        return reached


# -------------------------------------------------------------------------------- streams


async def formulate_live(
    prompt: str, *, client: LLMClient, settings: Settings, limits: Limits
) -> AsyncIterator[Event]:
    """Ask Claude for a model, validate it, and repair it once if validation fails."""
    started = time.monotonic()
    deadline = started + settings.formulate_timeout_s
    yield status("read")
    system = load_prompt("nl_to_ir")
    messages: list[dict[str, Any]] = [{"role": "user", "content": user_message(prompt)}]
    tracker = ProgressTracker()
    usage: Counter[str] = Counter()
    repaired: list[Issue] = []

    for attempt in (1, 2):
        reply: LLMReply | None = None
        try:
            async for update in client.stream_json(
                system=system,
                messages=messages,
                schema=formulation_schema(),
                effort=settings.anthropic_effort,
                max_tokens=settings.llm_max_tokens,
                deadline=deadline,
            ):
                if isinstance(update, TextProgress):
                    if attempt == 1:
                        for step in tracker.update(update.snapshot):
                            yield status(step)
                else:
                    reply = update
        except LLMError as exc:
            yield ErrorEvent(code=exc.code, message=exc.message)
            return
        if reply is None:  # pragma: no cover - the client always ends with a reply or raises
            yield ErrorEvent(code="api_error", message="The AI returned no answer. Try again.")
            return
        usage.update(reply.usage)
        if attempt == 1:
            yield status("validate")

        evaluation = await asyncio.to_thread(evaluate_answer, reply.text, prompt, limits)
        if evaluation.kind == "cannot_formulate":
            yield ErrorEvent(
                code="cannot_formulate",
                message=evaluation.message
                or "This doesn't read as an optimization problem. Describe the decisions, the goal "
                "and the limits.",
            )
            return
        blocking = evaluation.report.blocking_errors
        if blocking and attempt == 1:
            repaired = blocking
            n = len(blocking)
            yield status("validate", f"Fixing {n} validation issue{'s' if n != 1 else ''}")
            messages += [
                {"role": "assistant", "content": reply.content},
                {"role": "user", "content": repair_message(evaluation.report)},
            ]
            continue
        if evaluation.ir is None:
            yield ErrorEvent(
                code="invalid_model",
                message="The answer could not be read as a model. Try rephrasing the problem.",
            )
            return
        yield ResultEvent(
            ir=evaluation.ir,
            validation=evaluation.report,
            source=FormulationSource(
                kind="live",
                model=reply.model,
                attempts=attempt,
                elapsed_ms=round((time.monotonic() - started) * 1000),
                usage=dict(usage),
            ),
            notes=evaluation.notes,
            repaired_issues=repaired,
            answer=evaluation.answer,
        )
        return


_REPLAY_STEPS: tuple[Step, ...] = ("read", "data", "variables", "constraints", "validate")


async def _replay_steps(delay_s: float) -> AsyncIterator[StatusEvent]:
    for step in _REPLAY_STEPS:
        yield status(step)
        if delay_s > 0:
            await asyncio.sleep(delay_s)


async def replay_recording(
    recording: Recording, prompt: str, *, limits: Limits, delay_s: float
) -> AsyncIterator[Event]:
    """Serve a recorded answer through the same validation as a live one."""
    async for event in _replay_steps(delay_s):
        yield event
    evaluation = evaluate_answer(json.dumps(recording.output), prompt, limits)
    if evaluation.kind == "cannot_formulate" or evaluation.ir is None:
        yield ErrorEvent(code="cannot_formulate", message=evaluation.message)
        return
    yield ResultEvent(
        ir=evaluation.ir,
        validation=evaluation.report,
        source=FormulationSource(
            kind="recorded",
            model=recording.model,
            attempts=recording.attempts,
            elapsed_ms=recording.elapsed_ms,
            recorded_at=recording.recorded_at,
            usage=recording.usage,
            example_id=recording.example_id,
        ),
        notes=evaluation.notes,
        repaired_issues=recording.repaired_issues,
    )


async def replay_gold(
    problem: BenchmarkProblem, prompt: str, *, limits: Limits, delay_s: float
) -> AsyncIterator[Event]:
    """The benchmark's reference model, for an example prompt with no recording yet."""
    async for event in _replay_steps(delay_s):
        yield event
    report, _ = analyze_ir(problem.ir, source_text=prompt, limits=limits)
    yield ResultEvent(
        ir=problem.ir,
        validation=report,
        source=FormulationSource(kind="gold", example_id=problem.id),
        notes=[
            "No recorded answer exists for this example yet, so its reference model "
            "from the benchmark suite is shown."
        ],
    )
