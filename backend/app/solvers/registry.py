"""Solver catalogue and the "Auto" selection policy.

HiGHS is the default for every model class. OR-Tools offers alternatives the user can pick:
GLOP for linear programs and CP-SAT for models whose variables are all integer.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace

from pydantic import BaseModel

from app.ir.compiler import CompiledModel
from app.ir.validate import AnalyzedModel
from app.solvers import highs_pyomo, ortools_lp
from app.solvers.base import SolveOptions, SolveResult, SolverUnavailableError


class SolverInfo(BaseModel):
    id: str
    name: str
    available: bool
    handles: list[str]  # problem classes: LP, MILP, IP, BIP
    description: str


@dataclass(frozen=True)
class _Backend:
    id: str
    name: Callable[[], str]
    available: Callable[[], bool]
    handles: tuple[str, ...]
    description: str
    solve: Callable[[AnalyzedModel, SolveOptions], SolveResult]
    check: Callable[[CompiledModel], str | None]  # returns a reason it cannot solve the model


def _always(_: CompiledModel) -> str | None:
    return None


_BACKENDS: dict[str, _Backend] = {
    "highs": _Backend(
        "highs",
        highs_pyomo.solver_name,
        highs_pyomo.available,
        ("LP", "MILP", "IP", "BIP"),
        "Open-source LP/MILP solver (simplex, interior point, branch-and-cut), called through Pyomo.",
        highs_pyomo.solve,
        _always,
    ),
    ortools_lp.GLOP: _Backend(
        ortools_lp.GLOP,
        lambda: ortools_lp.solver_name(ortools_lp.GLOP),
        lambda: ortools_lp.available(ortools_lp.GLOP),
        ("LP",),
        "Google's primal/dual simplex solver from OR-Tools, for continuous linear programs.",
        ortools_lp.solve,
        ortools_lp.check_glop,
    ),
    ortools_lp.CPSAT: _Backend(
        ortools_lp.CPSAT,
        lambda: ortools_lp.solver_name(ortools_lp.CPSAT),
        lambda: ortools_lp.available(ortools_lp.CPSAT),
        ("IP", "BIP"),
        "OR-Tools' constraint-programming solver (SAT search plus LP), for all-integer models.",
        ortools_lp.solve,
        ortools_lp.check_cpsat,
    ),
}


def register(backend: _Backend) -> None:
    _BACKENDS[backend.id] = backend


def catalog() -> list[SolverInfo]:
    return [
        SolverInfo(
            id=b.id,
            name=b.name(),
            available=b.available(),
            handles=list(b.handles),
            description=b.description,
        )
        for b in _BACKENDS.values()
    ]


def choose(compiled: CompiledModel, requested: str) -> tuple[str, str]:
    """Pick a backend id and explain why."""
    if requested != "auto":
        if requested not in _BACKENDS:
            raise SolverUnavailableError(f"Unknown solver '{requested}'.")
        return requested, "Selected manually."
    cls = compiled.problem_class
    if cls == "LP":
        return (
            "highs",
            "Auto: continuous linear program, solved with HiGHS simplex (GLOP also fits).",
        )
    if cls in ("IP", "BIP"):
        return (
            "highs",
            "Auto: every variable is integer, solved with HiGHS branch-and-cut (CP-SAT also fits).",
        )
    return "highs", "Auto: mixed-integer model, solved with HiGHS branch-and-cut."


def solve(analyzed: AnalyzedModel, options: SolveOptions) -> SolveResult:
    solver_id, reason = choose(analyzed.compiled, options.solver)
    backend = _BACKENDS[solver_id]
    problem = backend.check(analyzed.compiled)
    if problem is not None:
        raise SolverUnavailableError(f"{backend.name()} cannot solve this model: {problem}")
    result = backend.solve(analyzed, replace(options, solver=solver_id))
    result.selection_reason = reason
    return result
