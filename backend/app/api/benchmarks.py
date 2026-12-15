"""The benchmark suite over HTTP, for the Benchmarks page.

``GET /api/benchmarks`` lists every problem with its known optimum, size and any recorded Claude
answer. ``POST /api/benchmarks/{id}/check`` grades one model of a problem against the known
optimum: the reference model, the recorded Claude answer, or a model the browser just got from
``/api/formulate`` (the live LLM benchmark streams through that endpoint, with its rate limits).
Grading only solves; it never calls Claude.
"""

from __future__ import annotations

import json
from functools import lru_cache
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.api.routes import limits_from
from app.benchmarks.grading import grade_model
from app.benchmarks.registry import BenchmarkProblem, get_problem, load_problems, with_inputs
from app.config import Settings, get_settings
from app.ir.validate import Limits
from app.llm.formulate import evaluate_answer
from app.llm.replay import Recording, find_recording
from app.pipeline import prepare

router = APIRouter(prefix="/api/benchmarks")

SettingsDep = Annotated[Settings, Depends(get_settings)]


class ExpectedSummary(BaseModel):
    status: str
    objective: float | None
    objective_name: str
    objective_unit: str | None
    sense: str
    reference: str
    needs_input: list[str]


class ModelSize(BaseModel):
    problem_class: str
    variables: int
    constraints: int


class RecordingSummary(BaseModel):
    model: str
    recorded_at: str
    attempts: int
    elapsed_ms: float
    output_tokens: int | None


class BenchmarkSummary(BaseModel):
    id: str
    title: str
    category: str
    tags: list[str]
    prompt: str
    expected: ExpectedSummary
    size: ModelSize | None
    recording: RecordingSummary | None


class CheckRequest(BaseModel):
    # reference: the benchmark's own model; recorded: Claude's recorded answer; model: `ir`
    source: Literal["reference", "recorded", "model"]
    ir: dict[str, Any] | None = None


class CheckResponse(BaseModel):
    id: str
    source: Literal["reference", "recorded", "model"]
    ok: bool
    detail: str
    status: str | None
    objective: float | None
    solver: str | None
    solve_time_ms: float | None
    recording: RecordingSummary | None = None


@lru_cache(maxsize=64)
def _size(problem_id: str) -> ModelSize | None:
    problem = get_problem(problem_id)
    _, report, _, _, _ = prepare(problem.ir, None, source_text=None, limits=Limits())
    needed = report.needs_input
    if needed and len(needed) == len(problem.expected.inputs):
        # Size the model as it is solved: with the numbers it asks for filled in.
        filled = with_inputs(
            problem.ir, [(n.param, n.key) for n in needed], problem.expected.inputs
        )
        _, report, _, _, _ = prepare(filled, None, source_text=None, limits=Limits())
    stats = report.stats
    if stats is None:
        return None
    return ModelSize(
        problem_class=stats.problem_class,
        variables=stats.variables,
        constraints=stats.constraints,
    )


def _recording(recording: Recording | None) -> RecordingSummary | None:
    if recording is None:
        return None
    return RecordingSummary(
        model=recording.model,
        recorded_at=recording.recorded_at,
        attempts=recording.attempts,
        elapsed_ms=recording.elapsed_ms,
        output_tokens=recording.usage.get("output_tokens"),
    )


def _summary(problem: BenchmarkProblem) -> BenchmarkSummary:
    objective = problem.ir.get("objective") or {}
    return BenchmarkSummary(
        id=problem.id,
        title=problem.title,
        category=problem.category,
        tags=problem.tags,
        prompt=problem.prompt,
        expected=ExpectedSummary(
            status=problem.expected.status,
            objective=problem.expected.objective,
            objective_name=str(objective.get("name") or "Objective"),
            objective_unit=objective.get("unit"),
            sense=str(objective.get("sense") or "maximize"),
            reference=problem.expected.reference,
            needs_input=problem.expected.needs_input,
        ),
        size=_size(problem.id),
        recording=_recording(find_recording(problem.prompt)),
    )


@router.get("", response_model=list[BenchmarkSummary])
def benchmarks() -> list[BenchmarkSummary]:
    return [_summary(p) for p in load_problems()]


@router.post("/{benchmark_id}/check", response_model=CheckResponse)
def check(benchmark_id: str, req: CheckRequest, settings: SettingsDep) -> CheckResponse:
    try:
        problem = get_problem(benchmark_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=f"Unknown benchmark '{benchmark_id}'.") from exc
    limits = limits_from(settings)
    recording = None
    if req.source == "reference":
        ir = problem.ir
    elif req.source == "recorded":
        recording = find_recording(problem.prompt)
        if recording is None:
            raise HTTPException(
                status_code=404, detail=f"No answer is recorded for '{benchmark_id}'."
            )
        evaluation = evaluate_answer(json.dumps(recording.output), problem.prompt, limits)
        if evaluation.ir is None:
            why = evaluation.message or "the recorded answer has no model"
            return CheckResponse(
                id=problem.id,
                source=req.source,
                ok=False,
                detail=f"The AI did not formulate it: {why}",
                status=None,
                objective=None,
                solver=None,
                solve_time_ms=None,
                recording=_recording(recording),
            )
        ir = evaluation.ir
    else:
        if req.ir is None:
            raise HTTPException(status_code=422, detail="Send the model to check as 'ir'.")
        ir = req.ir
    grade = grade_model(problem, ir, limits=limits, threads=settings.solver_threads)
    return CheckResponse(
        id=problem.id,
        source=req.source,
        ok=grade.ok,
        detail=grade.detail,
        status=grade.status,
        objective=grade.objective,
        solver=grade.solver,
        solve_time_ms=grade.solve_time_ms,
        recording=_recording(recording),
    )
