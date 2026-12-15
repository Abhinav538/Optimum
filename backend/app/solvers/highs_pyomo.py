"""Default backend: HiGHS through Pyomo's solver interface (LP and MILP)."""

from __future__ import annotations

import logging
import time
from typing import Any

from pyomo.contrib.solver.common.factory import SolverFactory
from pyomo.contrib.solver.common.results import SolutionStatus, TerminationCondition

from app.ir.pyomo_builder import build_pyomo_model
from app.ir.validate import AnalyzedModel
from app.solvers.base import SolveOptions, SolveResult, SolveStatus, clean, relative_gap

log = logging.getLogger(__name__)

SOLVER_ID = "highs"

_TERMINATION = {
    TerminationCondition.convergenceCriteriaSatisfied: SolveStatus.OPTIMAL,
    TerminationCondition.provenInfeasible: SolveStatus.INFEASIBLE,
    TerminationCondition.locallyInfeasible: SolveStatus.INFEASIBLE,
    TerminationCondition.unbounded: SolveStatus.UNBOUNDED,
    TerminationCondition.infeasibleOrUnbounded: SolveStatus.INFEASIBLE_OR_UNBOUNDED,
    TerminationCondition.maxTimeLimit: SolveStatus.TIME_LIMIT,
    TerminationCondition.iterationLimit: SolveStatus.TIME_LIMIT,
}


def _solver() -> Any:
    return SolverFactory("highs")


def solver_name() -> str:
    try:
        version = ".".join(str(p) for p in _solver().version())
    except Exception:  # pragma: no cover - defensive
        version = "?"
    return f"HiGHS {version} (via Pyomo)"


def available() -> bool:
    try:
        return bool(_solver().available())
    except Exception:  # pragma: no cover - defensive
        return False


def solve(analyzed: AnalyzedModel, options: SolveOptions) -> SolveResult:
    start = time.perf_counter()
    build = build_pyomo_model(analyzed)
    opt = _solver()
    try:
        res = opt.solve(
            build.model,
            time_limit=options.time_limit,
            load_solutions=False,
            raise_exception_on_nonoptimal_result=False,
            solver_options={"mip_rel_gap": options.mip_rel_gap, "threads": options.threads},
        )
    except Exception as exc:  # solver crashed or rejected the model
        log.exception("HiGHS via Pyomo failed")
        return SolveResult(
            SolveStatus.ERROR,
            SOLVER_ID,
            solver_name(),
            solve_time_ms=(time.perf_counter() - start) * 1000,
            message=f"HiGHS failed: {exc}",
        )
    elapsed = (time.perf_counter() - start) * 1000

    status = _TERMINATION.get(res.termination_condition, SolveStatus.ERROR)
    has_solution = res.solution_status in (SolutionStatus.optimal, SolutionStatus.feasible)
    if status is SolveStatus.TIME_LIMIT and has_solution:
        status = SolveStatus.FEASIBLE
    if status is SolveStatus.UNBOUNDED:
        has_solution = False

    values: list[float] | None = None
    objective = best_bound = None
    if has_solution and status.has_solution:
        primals = res.solution_loader.get_vars(build.var_data)
        values = [
            clean(float(primals[v])) if primals[v] is not None else 0.0 for v in build.var_data
        ]
        objective = analyzed.compiled.objective_value(values)
        best_bound = res.objective_bound if analyzed.compiled.is_mip else objective
        if best_bound is not None and abs(best_bound) == float("inf"):
            best_bound = None

    return SolveResult(
        status=status,
        solver_id=SOLVER_ID,
        solver_name=solver_name(),
        objective=clean(objective) if objective is not None else None,
        best_bound=best_bound,
        mip_gap=relative_gap(objective, best_bound) if analyzed.compiled.is_mip else None,
        values=values,
        solve_time_ms=elapsed,
        message=str(res.termination_condition.name),
    )
