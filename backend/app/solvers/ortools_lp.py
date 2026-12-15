"""OR-Tools alternatives to HiGHS, through OR-Tools' linear-solver wrapper (pywraplp).

GLOP is Google's simplex solver for linear programs. CP-SAT is OR-Tools' constraint
programming solver; it takes models whose variables are all integer and scales
fractional coefficients to integers itself.

Both report some unbounded models in an unhelpful way: GLOP calls an unbounded LP
infeasible, and CP-SAT gives up on one with an unknown status. So whenever they report
no solution, a second solve with the objective removed decides the status: a feasible
point means the objective was unbounded, none means the model is infeasible.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Any

import ortools
from ortools.linear_solver import pywraplp

from app.ir.compiler import CompiledModel
from app.ir.validate import AnalyzedModel
from app.solvers.base import SolveOptions, SolveResult, SolveStatus, clean, relative_gap

log = logging.getLogger(__name__)

GLOP = "glop"
CPSAT = "cpsat"


@dataclass(frozen=True)
class Engine:
    id: str
    backend: str  # pywraplp solver name
    label: str


ENGINES = {
    GLOP: Engine(GLOP, "GLOP", "GLOP"),
    CPSAT: Engine(CPSAT, "CP-SAT", "CP-SAT"),
}

_STATUS = {
    pywraplp.Solver.OPTIMAL: SolveStatus.OPTIMAL,
    pywraplp.Solver.FEASIBLE: SolveStatus.FEASIBLE,
    pywraplp.Solver.INFEASIBLE: SolveStatus.INFEASIBLE,
    pywraplp.Solver.UNBOUNDED: SolveStatus.UNBOUNDED,
    pywraplp.Solver.NOT_SOLVED: SolveStatus.TIME_LIMIT,
}


def solver_name(solver_id: str) -> str:
    return f"{ENGINES[solver_id].label} {ortools.__version__} (OR-Tools)"


def available(solver_id: str) -> bool:
    try:
        return pywraplp.Solver.CreateSolver(ENGINES[solver_id].backend) is not None
    except Exception:  # pragma: no cover - defensive
        return False


def check_glop(compiled: CompiledModel) -> str | None:
    if compiled.is_mip:
        return "GLOP solves linear programs only, and this model has integer variables"
    return None


def check_cpsat(compiled: CompiledModel) -> str | None:
    if compiled.problem_class not in ("IP", "BIP"):
        return "CP-SAT needs every variable to be integer, and this model has continuous ones"
    return None


def _build(
    compiled: CompiledModel, engine: Engine, *, objective: bool = True
) -> tuple[Any, list[Any]]:
    solver = pywraplp.Solver.CreateSolver(engine.backend)
    if solver is None:  # pragma: no cover - the wheel ships both engines
        raise RuntimeError(f"OR-Tools was built without {engine.label}.")
    inf = solver.infinity()
    xs = []
    for v in compiled.variables:
        lower = -inf if v.lower is None else v.lower
        upper = inf if v.upper is None else v.upper
        if v.domain == "binary":
            lower, upper = max(lower, 0.0), min(upper, 1.0)
        make = solver.IntVar if v.is_integer else solver.NumVar
        xs.append(make(lower, upper, f"x{v.index}"))
    for row in compiled.rows:
        lower = row.rhs if row.sense in (">=", "==") else -inf
        upper = row.rhs if row.sense in ("<=", "==") else inf
        constraint = solver.RowConstraint(lower, upper, f"r{row.index}")
        for j, coef in row.coefs.items():
            constraint.SetCoefficient(xs[j], coef)
    goal = solver.Objective()
    if objective:
        for j, coef in compiled.objective.items():
            goal.SetCoefficient(xs[j], coef)
        goal.SetOffset(compiled.objective_constant)
    if compiled.sense == "maximize":
        goal.SetMaximization()
    else:
        goal.SetMinimization()
    return solver, xs


def _run(solver: Any, options: SolveOptions, engine: Engine, mip: bool) -> int:
    solver.SetTimeLimit(max(1, int(options.time_limit * 1000)))
    if engine.id == CPSAT:
        solver.SetNumThreads(max(1, options.threads))  # CP-SAT races parallel workers
    params = pywraplp.MPSolverParameters()
    if mip:
        params.SetDoubleParam(params.RELATIVE_MIP_GAP, options.mip_rel_gap)
    return int(solver.Solve(params))


def _settle(compiled: CompiledModel, engine: Engine, options: SolveOptions) -> SolveStatus:
    """Infeasible or unbounded? Solve again without the objective to find out."""
    solver, _ = _build(compiled, engine, objective=False)
    code = _run(solver, options, engine, compiled.is_mip)
    if code in (pywraplp.Solver.OPTIMAL, pywraplp.Solver.FEASIBLE):
        return SolveStatus.UNBOUNDED
    if code == pywraplp.Solver.INFEASIBLE:
        return SolveStatus.INFEASIBLE
    return SolveStatus.INFEASIBLE_OR_UNBOUNDED


def solve(analyzed: AnalyzedModel, options: SolveOptions) -> SolveResult:
    compiled = analyzed.compiled
    engine = ENGINES[options.solver]
    name = solver_name(engine.id)
    start = time.perf_counter()
    try:
        solver, xs = _build(compiled, engine)
        code = _run(solver, options, engine, compiled.is_mip)
        status = _STATUS.get(code, SolveStatus.ERROR)
        notes: list[str] = []
        if status in (SolveStatus.INFEASIBLE, SolveStatus.UNBOUNDED, SolveStatus.ERROR):
            settled = _settle(compiled, engine, options)
            if settled is not status:
                notes.append(
                    f"{engine.label} could not classify the model on its own; a second solve "
                    f"without the objective showed it is {settled.value.replace('_', ' ')}."
                )
            status = settled
    except Exception as exc:
        log.exception("%s failed", engine.label)
        return SolveResult(
            SolveStatus.ERROR,
            engine.id,
            name,
            solve_time_ms=(time.perf_counter() - start) * 1000,
            message=f"{engine.label} failed: {exc}",
        )
    elapsed = (time.perf_counter() - start) * 1000

    values: list[float] | None = None
    objective = best_bound = None
    if status.has_solution:
        values = [clean(float(x.solution_value())) for x in xs]
        objective = compiled.objective_value(values)
        best_bound = solver.Objective().BestBound() if compiled.is_mip else objective
        if best_bound is not None and abs(best_bound) >= solver.infinity():
            best_bound = None
    return SolveResult(
        status=status,
        solver_id=engine.id,
        solver_name=name,
        objective=clean(objective) if objective is not None else None,
        best_bound=best_bound,
        mip_gap=relative_gap(objective, best_bound) if compiled.is_mip else None,
        values=values,
        solve_time_ms=elapsed,
        message=status.value,
        notes=notes,
    )
