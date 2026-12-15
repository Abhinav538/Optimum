"""The compiled model as a HiGHS problem, for analyses that need more than a solve.

Sensitivity needs duals, basis statuses and ranging; the infeasibility diagnosis needs
to switch rows on and off and relax them elastically; the unboundedness diagnosis needs
a primal ray. highspy exposes all of these directly, so the analyses build the model from
the compiled rows here instead of going through Pyomo. Both read the same compiled model,
so they describe the same problem the solver saw.

HiGHS conventions (checked in tests/test_analysis.py): ``row_dual`` is d(objective)/d(rhs)
and ``col_dual`` is d(objective)/d(value) for both senses, so no sign flips are needed.

Every instance is created by :func:`new_highs` with the process-wide thread count (see
``DEFAULT_THREADS``): HiGHS shares one thread pool per process and rejects a mismatch.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

import highspy
import numpy as np

from app.ir.compiler import CompiledModel, RowInstance
from app.solvers.base import DEFAULT_THREADS

INF = highspy.kHighsInf
Status = highspy.HighsModelStatus


def new_highs(threads: int = DEFAULT_THREADS) -> Any:
    h = highspy.Highs()
    h.setOptionValue("output_flag", False)
    h.setOptionValue("threads", threads)
    return h


def _bound(value: float | None, default: float) -> float:
    return default if value is None else float(value)


def row_bounds(row: RowInstance) -> tuple[float, float]:
    if row.sense == "<=":
        return -INF, row.rhs
    if row.sense == ">=":
        return row.rhs, INF
    return row.rhs, row.rhs


@dataclass
class HighsProblem:
    """A HiGHS instance holding the compiled model, plus what is needed to modify it."""

    h: Any  # highspy.Highs (untyped extension module)
    n: int  # model columns (elastic columns, when added, come after these)
    m: int  # rows
    lower: list[float]
    upper: list[float]

    def run(self, time_limit: float | None = None) -> Any:
        if time_limit is not None:
            self.h.setOptionValue("time_limit", max(0.01, time_limit))
        self.h.run()
        return self.h.getModelStatus()

    @property
    def objective(self) -> float:
        return float(self.h.getInfo().objective_function_value)

    def set_costs(self, costs: dict[int, float]) -> None:
        """Replace the whole objective (every column not listed gets cost 0)."""
        total = self.h.getNumCol()
        values = np.zeros(total)
        for j, c in costs.items():
            values[j] = c
        self.h.changeColsCost(total, np.arange(total, dtype=np.int32), values)

    def enable_rows(self, active: Iterable[int]) -> None:
        """Enforce only the rows in ``active``; the others are made free (ignored)."""
        keep = set(active)
        for i in range(self.m):
            lo, hi = (self.lower[i], self.upper[i]) if i in keep else (-INF, INF)
            self.h.changeRowBounds(i, lo, hi)


def build_problem(
    compiled: CompiledModel,
    *,
    integer: bool,
    fixed: dict[int, float] | None = None,
    objective: bool = True,
    presolve: bool = True,
    threads: int = DEFAULT_THREADS,
) -> HighsProblem:
    """``integer=False`` gives the LP relaxation; ``fixed`` pins columns to values."""
    h = new_highs(threads)
    if not presolve:
        h.setOptionValue("presolve", "off")

    n = len(compiled.variables)
    lower = np.array([_bound(v.lower, -INF) for v in compiled.variables], dtype=float)
    upper = np.array([_bound(v.upper, INF) for v in compiled.variables], dtype=float)
    for v in compiled.variables:
        if v.domain == "binary":
            lower[v.index], upper[v.index] = max(lower[v.index], 0.0), min(upper[v.index], 1.0)
    for j, value in (fixed or {}).items():
        lower[j] = upper[j] = value
    if n:
        h.addVars(n, lower, upper)

    m = len(compiled.rows)
    row_lo: list[float] = []
    row_hi: list[float] = []
    starts: list[int] = []
    indices: list[int] = []
    values: list[float] = []
    for row in compiled.rows:
        lo, hi = row_bounds(row)
        row_lo.append(lo)
        row_hi.append(hi)
        starts.append(len(indices))
        for j, c in row.coefs.items():
            indices.append(j)
            values.append(c)
    if m:
        h.addRows(
            m,
            np.array(row_lo, dtype=float),
            np.array(row_hi, dtype=float),
            len(indices),
            np.array(starts, dtype=np.int32),
            np.array(indices, dtype=np.int32),
            np.array(values, dtype=float),
        )

    if integer and compiled.is_mip:
        ints = [
            v.index for v in compiled.variables if v.is_integer and v.index not in (fixed or {})
        ]
        if ints:
            h.changeColsIntegrality(
                len(ints),
                np.array(ints, dtype=np.int32),
                np.array([highspy.HighsVarType.kInteger] * len(ints)),
            )

    problem = HighsProblem(h, n, m, row_lo, row_hi)
    if objective and n:
        problem.set_costs(compiled.objective)
        h.changeObjectiveOffset(compiled.objective_constant)
        if compiled.sense == "maximize":
            h.changeObjectiveSense(highspy.ObjSense.kMaximize)
    return problem


def finite(value: float, tol: float = 1e20) -> float | None:
    """None for HiGHS infinities (an unlimited range)."""
    return None if abs(value) >= tol else float(value)


def tidy(value: float, scale: float = 1.0) -> float:
    """Clear solver noise: 1e-13 -> 0, 59.9999999999 -> 60, -0.0 -> 0."""
    tol = 1e-9 * max(1.0, abs(scale))
    if abs(value) <= tol:
        return 0.0
    rounded = round(value)
    if abs(value - rounded) <= 1e-9 * max(1.0, abs(value)):
        return float(rounded) + 0.0
    return float(value) + 0.0
