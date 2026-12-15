"""The deterministic pipeline: IR (+ slider overrides) -> validate -> solve -> analyse.

Everything the UI shows for a model comes from :func:`solve_model`. It is used
by ``POST /api/solve``, by the streaming formulation endpoint after Claude has
produced an IR, and by the benchmark suite.
"""

from __future__ import annotations

import logging
import threading
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError

from app.analysis.diagnosis import (
    Diagnosis,
    diagnose_infeasible,
    diagnose_unbounded,
    resolve_ambiguous,
)
from app.analysis.geometry import Region2D, Viewport, region_2d
from app.analysis.links import row_links
from app.analysis.sensitivity import SensitivityReport, compute_sensitivity
from app.analysis.tunables import Tunable, apply_overrides, find_tunables
from app.ir.compiler import CompiledModel, sense_holds
from app.ir.issues import error
from app.ir.latex import LatexOutput, render_latex
from app.ir.schema import ModelIR
from app.ir.validate import (
    AnalyzedModel,
    Limits,
    ValidationReport,
    analyze_ir,
    preview_model,
    pydantic_issues,
)
from app.solvers import registry
from app.solvers.base import (
    DEFAULT_THREADS,
    SolveOptions,
    SolveResult,
    SolverUnavailableError,
    SolveStatus,
)

log = logging.getLogger(__name__)

# Pyomo model construction is not guaranteed to be thread-safe, so model
# building + solving is serialized. Solves here take milliseconds; a production
# deployment would move them to a process pool.
_SOLVE_LOCK = threading.Lock()

STATUS_MESSAGES = {
    SolveStatus.OPTIMAL: "Optimal solution found",
    SolveStatus.FEASIBLE: "Feasible solution (time limit reached before optimality was proven)",
    SolveStatus.INFEASIBLE: "No solution satisfies every constraint",
    SolveStatus.UNBOUNDED: "The objective can improve without limit",
    SolveStatus.INFEASIBLE_OR_UNBOUNDED: "The model is infeasible or unbounded",
    SolveStatus.TIME_LIMIT: "Time limit reached before any solution was found",
    SolveStatus.ERROR: "The solver reported an error",
}


class VariableValue(BaseModel):
    index: int
    name: str
    key: list[str]
    label: str
    title: str
    unit: str | None
    domain: str
    value: float | None


class ConstraintValue(BaseModel):
    index: int
    id: str
    key: list[str]
    label: str
    title: str
    sense: str
    rhs: float
    activity: float | None
    slack: float | None
    binding: bool | None


class SolutionPayload(BaseModel):
    status: str
    status_message: str
    objective: float | None
    objective_name: str
    objective_unit: str | None
    sense: str
    solver_id: str
    solver_name: str
    selection_reason: str
    solve_time_ms: float
    mip_gap: float | None
    best_bound: float | None
    problem_class: str
    variables: list[VariableValue]
    constraints: list[ConstraintValue]
    notes: list[str] = Field(default_factory=list)


class BarItem(BaseModel):
    label: str
    title: str
    value: float
    name: str = ""  # variable name, e.g. "ship"; groups the instances of an indexed variable
    key: list[str] = Field(default_factory=list)  # e.g. ["Seattle", "Chicago"]


class UtilizationItem(BaseModel):
    row_index: int
    constraint_id: str
    key: list[str] = Field(default_factory=list)
    label: str
    title: str
    activity: float  # the row as the solver sees it: activity <sense> rhs
    rhs: float
    # The same row with every term on the side where it counts positively, so that
    # "shipped − capacity·open ≤ 0" reads 7,000 ≤ 9,000 rather than −2,000 ≤ 0.
    left: float
    right: float
    sense: str
    ratio: float | None  # left / right for <= rows, right / left for >= rows
    binding: bool


class PlotPayload(BaseModel):
    kind: Literal["region", "bars"]
    region: Region2D | None = None
    variables: list[BarItem] = Field(default_factory=list)
    utilization: list[UtilizationItem] = Field(default_factory=list)
    axes_options: list[BarItem] = Field(default_factory=list)
    axes: list[str] | None = None


class ModelResult(BaseModel):
    ir: dict[str, Any] | None
    validation: ValidationReport
    latex: LatexOutput | None = None
    solution: SolutionPayload | None = None
    sensitivity: SensitivityReport | None = None
    diagnosis: Diagnosis | None = None
    plot: PlotPayload | None = None
    tunables: list[Tunable] = Field(default_factory=list)
    ignored_overrides: list[str] = Field(default_factory=list)


def _limits(max_variables: int, max_constraints: int) -> Limits:
    return Limits(max_variables=max_variables, max_constraints=max_constraints)


def prepare(
    raw_ir: dict[str, Any] | ModelIR,
    overrides: dict[str, float] | None,
    *,
    source_text: str | None,
    limits: Limits,
) -> tuple[ModelIR | None, ValidationReport, AnalyzedModel | None, list[Tunable], list[str]]:
    """Parse, apply slider overrides (relative to the base IR) and validate.

    Tunables always describe the *base* model: slider ranges and literal spans must not move
    while the user drags. Only ``value`` reflects the override that was applied.
    """
    try:
        base = raw_ir if isinstance(raw_ir, ModelIR) else ModelIR.model_validate(raw_ir)
    except ValidationError as exc:
        return None, ValidationReport(ok=False, issues=pydantic_issues(exc)), None, [], []

    if not overrides:
        report, analyzed = analyze_ir(base, source_text=source_text, limits=limits)
        return base, report, analyzed, find_tunables(analyzed) if analyzed else [], []

    base_report, base_model = analyze_ir(base, limits=limits)
    if base_model is None:
        return base, base_report, None, [], list(overrides)
    base_tunables = find_tunables(base_model)
    effective, ignored = apply_overrides(base, base_tunables, overrides)
    report, analyzed = analyze_ir(effective, source_text=source_text, limits=limits)
    applied = {k: float(v) for k, v in overrides.items() if k not in ignored}
    tunables = [
        t.model_copy(update={"value": applied[t.id]}) if t.id in applied else t
        for t in base_tunables
    ]
    return effective, report, analyzed, tunables, ignored


def build_solution(compiled: CompiledModel, result: SolveResult, ir: ModelIR) -> SolutionPayload:
    values = result.values
    variables = [
        VariableValue(
            index=v.index,
            name=v.name,
            key=list(v.key),
            label=v.label,
            title=v.title,
            unit=v.unit,
            domain=v.domain,
            value=values[v.index] if values else None,
        )
        for v in compiled.variables
    ]
    constraints = []
    for row in compiled.rows:
        activity = row.activity(values) if values else None
        slack = binding = None
        if activity is not None:
            if row.sense == "<=":
                slack = row.rhs - activity
            elif row.sense == ">=":
                slack = activity - row.rhs
            else:
                slack = abs(activity - row.rhs)
            binding = abs(activity - row.rhs) <= 1e-6 * max(1.0, abs(row.rhs))
            slack = 0.0 if abs(slack) < 1e-9 * max(1.0, abs(row.rhs)) else slack
        constraints.append(
            ConstraintValue(
                index=row.index,
                id=row.constraint_id,
                key=list(row.key),
                label=row.label,
                title=row.title,
                sense=row.sense,
                rhs=row.rhs,
                activity=activity,
                slack=slack,
                binding=binding,
            )
        )
    notes = list(result.notes)
    if values is not None:
        violated = [
            r.label
            for r in compiled.rows
            if not sense_holds(r.activity(values), r.sense, r.rhs, 1e-5 * max(1.0, abs(r.rhs)))
        ]
        if violated:
            notes.append(f"Solver tolerance: {', '.join(violated[:3])} slightly violated.")
    return SolutionPayload(
        status=result.status.value,
        status_message=result.message
        if result.status is SolveStatus.ERROR
        else STATUS_MESSAGES[result.status],
        objective=result.objective,
        objective_name=ir.objective.name,
        objective_unit=ir.objective.unit,
        sense=ir.objective.sense,
        solver_id=result.solver_id,
        solver_name=result.solver_name,
        selection_reason=result.selection_reason,
        solve_time_ms=round(result.solve_time_ms, 2),
        mip_gap=result.mip_gap,
        best_bound=result.best_bound,
        problem_class=compiled.problem_class,
        variables=variables,
        constraints=constraints,
        notes=notes,
    )


def build_plot(
    compiled: CompiledModel,
    values: list[float] | None,
    axes: list[str] | None,
    viewport: Viewport | None = None,
) -> PlotPayload:
    n = len(compiled.variables)
    if n == 2:
        return PlotPayload(
            kind="region",
            region=region_2d(compiled, 0, 1, values, viewport),
            axes=[v.label for v in compiled.variables],
        )

    bars = [
        BarItem(
            label=v.label,
            title=v.title,
            value=values[v.index] if values else 0.0,
            name=v.name,
            key=list(v.key),
        )
        for v in compiled.variables
    ][:200]
    utilization: list[UtilizationItem] = []
    if values is not None:
        for row in compiled.rows[:200]:
            act = row.activity(values)
            left, right = row.sides(values)
            ratio = (
                left / right
                if row.sense == "<=" and right > 0
                else (right / left if row.sense == ">=" and left > 0 else None)
            )
            utilization.append(
                UtilizationItem(
                    row_index=row.index,
                    constraint_id=row.constraint_id,
                    key=list(row.key),
                    label=row.label,
                    title=row.title,
                    activity=act,
                    rhs=row.rhs,
                    left=left,
                    right=right,
                    sense=row.sense,
                    ratio=ratio,
                    binding=abs(act - row.rhs) <= 1e-6 * max(1.0, abs(row.rhs)),
                )
            )
    payload = PlotPayload(
        kind="bars",
        variables=bars,
        utilization=utilization,
        axes_options=[
            BarItem(label=v.label, title=v.title, value=values[v.index] if values else 0.0)
            for v in compiled.variables
        ][:300],
    )
    if axes and len(axes) == 2 and axes[0] != axes[1]:
        lookup = {v.label: v.index for v in compiled.variables}
        if axes[0] in lookup and axes[1] in lookup:
            payload.region = region_2d(compiled, lookup[axes[0]], lookup[axes[1]], values, viewport)
            payload.axes = list(axes)
    return payload


def solve_model(
    raw_ir: dict[str, Any] | ModelIR,
    *,
    overrides: dict[str, float] | None = None,
    solver: str = "auto",
    time_limit: float = 10.0,
    plot_axes: list[str] | None = None,
    plot_viewport: Viewport | None = None,
    source_text: str | None = None,
    limits: Limits | None = None,
    threads: int = DEFAULT_THREADS,
    analyses: bool = True,
) -> ModelResult:
    limits = limits or Limits()
    effective, report, analyzed, tunables, ignored = prepare(
        raw_ir, overrides, source_text=source_text, limits=limits
    )
    ir_json = effective.model_dump(mode="json") if effective is not None else None
    result = ModelResult(
        ir=ir_json, validation=report, tunables=tunables, ignored_overrides=ignored
    )
    if analyzed is None:
        if effective is not None and report.needs_input:
            # Only numbers are missing: show the formulation with the gaps boxed.
            preview = preview_model(effective)
            result.latex = render_latex(preview) if preview else None
        return result

    result.latex = render_latex(analyzed)
    options = SolveOptions(solver=solver, time_limit=time_limit, threads=threads)
    try:
        with _SOLVE_LOCK:
            solved = registry.solve(analyzed, options)
    except SolverUnavailableError as exc:
        report.issues.append(error("SOLVER_UNAVAILABLE", str(exc), "/solver"))
        report.ok = False
        return result

    compiled = analyzed.compiled
    result.solution = build_solution(compiled, solved, analyzed.ir)
    if solved.status is SolveStatus.INFEASIBLE_OR_UNBOUNDED:
        with _SOLVE_LOCK:
            _settle(result.solution, analyzed, threads)
    result.plot = build_plot(compiled, solved.values, plot_axes, plot_viewport)
    if analyses:
        with _SOLVE_LOCK:
            _attach_analyses(result, analyzed, solved, tunables, threads)
    return result


def _settle(solution: SolutionPayload, analyzed: AnalyzedModel, threads: int) -> None:
    """Turn "infeasible or unbounded" (what MIP solvers often report) into one of the two."""
    try:
        verdict = resolve_ambiguous(analyzed, threads=threads)
    except Exception:  # keep the solver's own answer
        log.exception("could not settle infeasible-or-unbounded for %s", analyzed.ir.name)
        return
    if verdict is None:
        return
    status = SolveStatus(verdict)
    solution.status = status.value
    solution.status_message = STATUS_MESSAGES[status]
    solution.notes.append(
        f"The solver could only tell the model is infeasible or unbounded; a feasibility check "
        f"showed it is {verdict}."
    )


def _attach_analyses(
    result: ModelResult,
    analyzed: AnalyzedModel,
    solved: SolveResult,
    tunables: list[Tunable],
    threads: int,
) -> None:
    """Sensitivity for solved models; a diagnosis for infeasible or unbounded ones."""
    links = row_links(analyzed, tunables)
    # The status after any settling of "infeasible or unbounded" (see _settle).
    status = SolveStatus(result.solution.status) if result.solution else solved.status
    try:
        if status.has_solution:
            result.sensitivity = compute_sensitivity(analyzed, solved, links, threads=threads)
            return
        if status is SolveStatus.INFEASIBLE:
            result.diagnosis = diagnose_infeasible(analyzed, links, threads=threads)
        elif status is SolveStatus.UNBOUNDED:
            result.diagnosis = diagnose_unbounded(analyzed, threads=threads)
    except Exception:  # an analysis must never take the solve result down with it
        log.exception("analysis failed for %s", analyzed.ir.name)
