"""HTTP API. Every endpoint is a thin wrapper around deterministic modules."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app import __version__
from app.analysis.geometry import Viewport
from app.benchmarks.registry import get_problem, load_problems
from app.config import Settings, get_settings
from app.ir.latex import LatexOutput, render_latex
from app.ir.schema import ir_json_schema
from app.ir.validate import Limits, ValidationReport, analyze_ir
from app.llm.explain import has_recorded_explanations
from app.llm.replay import recorded_example_ids
from app.pipeline import ModelResult, solve_model
from app.solvers import registry

router = APIRouter(prefix="/api")

SolverChoice = Literal["auto", "highs", "glop", "cpsat"]
SettingsDep = Annotated[Settings, Depends(get_settings)]


def limits_from(settings: Settings) -> Limits:
    return Limits(max_variables=settings.max_variables, max_constraints=settings.max_constraints)


class SolveRequest(BaseModel):
    ir: dict[str, Any]
    overrides: dict[str, float] = Field(default_factory=dict, max_length=500)
    solver: SolverChoice = "auto"
    time_limit: float | None = Field(default=None, gt=0)
    plot_axes: list[str] | None = Field(default=None, max_length=2)
    plot_viewport: Viewport | None = None
    source_text: str | None = Field(default=None, max_length=8000)


class ValidateRequest(BaseModel):
    ir: dict[str, Any]
    source_text: str | None = Field(default=None, max_length=8000)


class ValidateResponse(BaseModel):
    validation: ValidationReport
    latex: LatexOutput | None


class ExampleSummary(BaseModel):
    id: str
    title: str
    category: str
    tags: list[str]
    prompt: str
    recorded: bool  # a recorded Claude formulation is served for this prompt


@router.get("/health")
def health() -> dict[str, Any]:
    return {"status": "ok", "version": __version__}


@router.get("/config")
def config(settings: SettingsDep) -> dict[str, Any]:
    live = settings.llm_configured and not settings.demo_mode
    return {
        "version": __version__,
        "demo_mode": settings.demo_mode,
        "llm_configured": settings.llm_configured,
        "llm_available": live,
        # "Explain this result": any result, only recorded ones (the examples), or not at all.
        "explanations": "live" if live else "recorded" if has_recorded_explanations() else "off",
        "model": settings.anthropic_model,
        "solvers": [s.model_dump() for s in registry.catalog()],
        "limits": {
            "max_variables": settings.max_variables,
            "max_constraints": settings.max_constraints,
            "default_time_limit_s": settings.default_time_limit_s,
            "max_time_limit_s": settings.max_time_limit_s,
            "max_prompt_chars": settings.max_prompt_chars,
        },
    }


@router.get("/schema/ir")
def schema() -> dict[str, Any]:
    return ir_json_schema()


@router.get("/examples", response_model=list[ExampleSummary])
def examples() -> list[ExampleSummary]:
    recorded = recorded_example_ids()
    return [
        ExampleSummary(
            id=p.id,
            title=p.title,
            category=p.category,
            tags=p.tags,
            prompt=p.prompt,
            recorded=p.id in recorded,
        )
        for p in load_problems()
    ]


@router.get("/examples/{example_id}")
def example(example_id: str) -> dict[str, Any]:
    try:
        problem = get_problem(example_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=f"Unknown example '{example_id}'.") from exc
    return problem.model_dump()


@router.post("/solve", response_model=ModelResult, response_model_exclude_none=False)
def solve(req: SolveRequest, settings: SettingsDep) -> ModelResult:
    time_limit = min(req.time_limit or settings.default_time_limit_s, settings.max_time_limit_s)
    return solve_model(
        req.ir,
        overrides=req.overrides,
        solver=req.solver,
        time_limit=time_limit,
        plot_axes=req.plot_axes,
        plot_viewport=req.plot_viewport,
        source_text=req.source_text,
        limits=limits_from(settings),
        threads=settings.solver_threads,
    )


@router.post("/validate", response_model=ValidateResponse)
def validate(req: ValidateRequest, settings: SettingsDep) -> ValidateResponse:
    report, analyzed = analyze_ir(req.ir, source_text=req.source_text, limits=limits_from(settings))
    return ValidateResponse(validation=report, latex=render_latex(analyzed) if analyzed else None)
