"""Formulate benchmark prompts with Claude and check each answer against the known optimum.

Used by ``optimum-bench llm`` (the LLM benchmark) and ``optimum-bench llm --record`` (which
saves verified answers as the recordings served for the example prompts).
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from app.benchmarks.grading import grade_model
from app.benchmarks.registry import BenchmarkProblem
from app.config import Settings
from app.ir.validate import Limits
from app.llm.client import LLMClient
from app.llm.formulate import (
    ErrorEvent,
    ResultEvent,
    StatusEvent,
    evaluate_answer,
    formulate_live,
)
from app.llm.replay import Recording, find_recording


@dataclass
class LLMRun:
    problem: BenchmarkProblem
    ok: bool
    detail: str
    objective: float | None = None
    attempts: int = 0
    seconds: float = 0.0
    model: str | None = None
    usage: dict[str, int] = field(default_factory=dict)
    result: ResultEvent | None = field(default=None, repr=False)


async def formulate_once(
    prompt: str,
    client: LLMClient,
    settings: Settings,
    on_status: Callable[[StatusEvent], None] | None = None,
) -> ResultEvent | ErrorEvent:
    limits = Limits(max_variables=settings.max_variables, max_constraints=settings.max_constraints)
    async for event in formulate_live(prompt, client=client, settings=settings, limits=limits):
        if isinstance(event, StatusEvent):
            if on_status:
                on_status(event)
        else:
            return event
    return ErrorEvent(code="internal", message="The formulation ended without a result.")


def check_result(problem: BenchmarkProblem, result: ResultEvent) -> tuple[bool, str, float | None]:
    """Does Claude's model reach the benchmark's known optimum (after any asked-for inputs)?"""
    grade = grade_model(problem, result.ir)
    return grade.ok, grade.detail, grade.objective


async def run_problem(
    problem: BenchmarkProblem,
    client: LLMClient,
    settings: Settings,
    on_status: Callable[[StatusEvent], None] | None = None,
) -> LLMRun:
    started = time.monotonic()
    event = await formulate_once(problem.prompt, client, settings, on_status)
    seconds = time.monotonic() - started
    if isinstance(event, ErrorEvent):
        return LLMRun(problem, False, f"{event.code}: {event.message}", seconds=seconds)
    ok, detail, objective = check_result(problem, event)
    return LLMRun(
        problem,
        ok,
        detail,
        objective=objective,
        attempts=event.source.attempts,
        seconds=seconds,
        model=event.source.model,
        usage=event.source.usage,
        result=event,
    )


def to_recording(run: LLMRun, client: LLMClient, settings: Settings) -> Recording:
    assert run.result is not None
    assert run.result.answer is not None
    return Recording(
        example_id=run.problem.id,
        prompt=run.problem.prompt,
        requested_model=client.model,
        model=run.model or client.model,
        effort=settings.anthropic_effort,
        recorded_at=datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        attempts=run.attempts,
        elapsed_ms=round(run.seconds * 1000),
        usage=run.usage,
        output=run.result.answer,
        repaired_issues=run.result.repaired_issues,
    )


def served_models(problem: BenchmarkProblem) -> list[tuple[str, dict[str, Any]]]:
    """The models the UI can show for an example, each with a short description.

    An example chip serves Claude's recorded formulation when there is one (the reference
    model otherwise), and the Benchmarks page always opens the reference model. Recorded
    explanations must match one of these exactly, so they are recorded for each.
    """
    models: list[tuple[str, dict[str, Any]]] = []
    recording = find_recording(problem.prompt)
    if recording is not None:
        evaluation = evaluate_answer(json.dumps(recording.output), problem.prompt, Limits())
        if evaluation.ir is not None:
            models.append(("recorded formulation", evaluation.ir))
    models.append(("reference model", problem.ir))
    return models
