"""Solver-independent result types."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum


class SolveStatus(StrEnum):
    OPTIMAL = "optimal"
    FEASIBLE = "feasible"  # stopped early (time limit) with an incumbent
    INFEASIBLE = "infeasible"
    UNBOUNDED = "unbounded"
    INFEASIBLE_OR_UNBOUNDED = "infeasible_or_unbounded"
    TIME_LIMIT = "time_limit"  # stopped early without any solution
    ERROR = "error"

    @property
    def has_solution(self) -> bool:
        return self in (SolveStatus.OPTIMAL, SolveStatus.FEASIBLE)


class SolverUnavailableError(RuntimeError):
    """The chosen solver cannot handle this model (e.g. GLOP with integer variables)."""


# HiGHS runs one thread pool per process, sized by the first solve that uses it; a later
# instance asking for a different size fails. Every HiGHS instance (Pyomo solves and the
# analyses) therefore passes the same count: this default, or SOLVER_THREADS in the API.
DEFAULT_THREADS = 4


@dataclass(frozen=True)
class SolveOptions:
    solver: str = "auto"  # auto | highs | glop | cpsat
    time_limit: float = 10.0  # seconds
    mip_rel_gap: float = 1e-6
    threads: int = DEFAULT_THREADS


@dataclass
class SolveResult:
    status: SolveStatus
    solver_id: str
    solver_name: str
    objective: float | None = None
    best_bound: float | None = None
    mip_gap: float | None = None
    values: list[float] | None = None  # aligned with CompiledModel.variables
    solve_time_ms: float = 0.0
    message: str = ""
    selection_reason: str = ""
    notes: list[str] = field(default_factory=list)


def relative_gap(objective: float | None, bound: float | None) -> float | None:
    if objective is None or bound is None:
        return None
    return abs(bound - objective) / max(1e-10, abs(objective))


def clean(value: float, tol: float = 1e-9) -> float:
    """Round away solver noise like 59.999999999 or -0.0."""
    rounded = round(value)
    if abs(value - rounded) <= tol * max(1.0, abs(value)):
        return float(rounded) + 0.0
    return value + 0.0
