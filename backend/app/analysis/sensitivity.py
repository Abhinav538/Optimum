"""Shadow prices, reduced costs and ranging for a solved model.

For an LP these are exact. A mixed-integer model has no duals of its own, so the report is
computed on a related LP and says which one:

* ``fixed_integer`` (MILP with continuous variables): the integer decisions are fixed at
  their optimal values and the remaining LP is re-solved. The prices describe the
  continuous part of the plan given those decisions, as commercial solvers do.
* ``lp_relaxation`` (every variable integer): integrality is dropped. When the relaxation
  reaches the same optimum the numbers describe the integer model near this solution;
  otherwise they are indicative only, and the note says so.

Every number is reported in the direction a reader expects, whatever the objective sense:
``shadow_price`` is the change in the objective per unit increase of the right-hand side
and ``reduced_cost`` the change per unit a variable is forced away from its bound.
"""

from __future__ import annotations

from typing import Literal

import highspy
from pydantic import BaseModel

from app.analysis.highs_lp import Status, build_problem, finite, tidy
from app.analysis.links import RowLink, format_row
from app.ir.validate import AnalyzedModel
from app.solvers.base import DEFAULT_THREADS, SolveResult

MAX_ROWS_REPORTED = 300
MAX_SIZE = 20_000  # rows + columns; larger models skip sensitivity

Method = Literal["lp", "lp_relaxation", "fixed_integer"]


class RowSensitivity(BaseModel):
    index: int
    id: str
    key: list[str]
    label: str
    title: str
    expression: str
    sense: str
    rhs: float  # the limit as the user sees it (the slider value when the row is linked)
    activity: float
    slack: float
    binding: bool
    shadow_price: float  # objective change per unit increase of rhs
    rhs_lower: float | None  # the shadow price holds for rhs in [rhs_lower, rhs_upper]
    rhs_upper: float | None  # (None: no limit on that side)
    unit: str | None  # unit of rhs (so the price is objective_unit per unit)
    tunable_id: str | None


class VariableSensitivity(BaseModel):
    index: int
    name: str
    key: list[str]
    label: str
    title: str
    unit: str | None
    value: float
    cost: float  # objective coefficient
    reduced_cost: float  # objective change per unit the variable is forced off its bound
    cost_lower: float | None  # the plan stays optimal for costs in [cost_lower, cost_upper]
    cost_upper: float | None
    basic: bool
    fixed: bool  # integer variable held at its optimal value (fixed_integer method)


class SensitivityReport(BaseModel):
    method: Method
    note: str
    objective: float  # objective of the LP the numbers come from
    objective_unit: str | None
    degenerate: bool
    rows: list[RowSensitivity]
    variables: list[VariableSensitivity]
    truncated: bool


def _method(analyzed: AnalyzedModel) -> Method:
    compiled = analyzed.compiled
    if not compiled.is_mip:
        return "lp"
    if compiled.n_integer < len(compiled.variables):
        return "fixed_integer"
    return "lp_relaxation"


def _num(value: float) -> str:
    return f"{value:,.6g}"


def _range(record: object, j: int) -> float | None:
    value = finite(record.value_[j])  # type: ignore[attr-defined]
    return None if value is None else tidy(value)


def compute_sensitivity(
    analyzed: AnalyzedModel,
    solved: SolveResult,
    links: dict[int, RowLink],
    *,
    threads: int = DEFAULT_THREADS,
) -> SensitivityReport | None:
    compiled = analyzed.compiled
    if solved.values is None or not compiled.variables:
        return None
    if len(compiled.rows) + len(compiled.variables) > MAX_SIZE:
        return None
    method = _method(analyzed)
    fixed = (
        {v.index: float(round(solved.values[v.index])) for v in compiled.variables if v.is_integer}
        if method == "fixed_integer"
        else None
    )
    problem = build_problem(compiled, integer=False, fixed=fixed, threads=threads)
    if problem.run(time_limit=5.0) != Status.kOptimal:
        return None
    h = problem.h
    sol = h.getSolution()
    basis = h.getBasis()
    ranging_ok, ranging = h.getRanging()
    has_ranging = ranging_ok == highspy.HighsStatus.kOk
    lp_objective = tidy(problem.objective)

    basic = highspy.HighsBasisStatus.kBasic
    degenerate = False
    rows: list[RowSensitivity] = []
    for row in compiled.rows:
        i = row.index
        scale = max(1.0, abs(row.rhs))
        activity = tidy(sol.row_value[i], scale)
        slack = tidy(abs(row.rhs - activity), scale)
        is_basic = basis.row_status[i] == basic
        binding = not is_basic or slack == 0.0
        if is_basic and slack == 0.0:
            degenerate = True
        if is_basic or not has_ranging:
            # Not binding: the price is 0 until the limit reaches the current activity.
            lo, hi = (activity, None) if row.sense == "<=" else (None, activity)
            if row.sense == "==":
                lo = hi = row.rhs
        else:
            lo = finite(ranging.row_bound_dn.value_[i])
            hi = finite(ranging.row_bound_up.value_[i])
        link = links.get(i)
        to_limit = link.to_limit if link else (lambda x: x)
        rows.append(
            RowSensitivity(
                index=i,
                id=row.constraint_id,
                key=list(row.key),
                label=row.label,
                title=row.title,
                expression=format_row(compiled, row),
                sense=row.sense,
                rhs=to_limit(row.rhs),
                activity=to_limit(activity),
                slack=slack,
                binding=binding,
                shadow_price=0.0 if is_basic else tidy(sol.row_dual[i]),
                rhs_lower=None if lo is None else to_limit(tidy(lo, scale)),
                rhs_upper=None if hi is None else to_limit(tidy(hi, scale)),
                unit=link.tunable.unit if link else None,
                tunable_id=link.tunable.id if link else None,
            )
        )

    variables: list[VariableSensitivity] = []
    for v in compiled.variables:
        j = v.index
        value = tidy(sol.col_value[j])
        is_basic = basis.col_status[j] == basic
        at_bound = (v.lower is not None and value == tidy(v.lower)) or (
            v.upper is not None and value == tidy(v.upper)
        )
        if is_basic and at_bound:
            degenerate = True
        is_fixed = fixed is not None and j in fixed
        variables.append(
            VariableSensitivity(
                index=j,
                name=v.name,
                key=list(v.key),
                label=v.label,
                title=v.title,
                unit=v.unit,
                value=value,
                cost=tidy(compiled.objective.get(j, 0.0)),
                reduced_cost=0.0 if is_basic else tidy(sol.col_dual[j]),
                cost_lower=None if is_fixed or not has_ranging else _range(ranging.col_cost_dn, j),
                cost_upper=None if is_fixed or not has_ranging else _range(ranging.col_cost_up, j),
                basic=is_basic,
                fixed=is_fixed,
            )
        )

    return SensitivityReport(
        method=method,
        note=_note(method, lp_objective, solved.objective, degenerate),
        objective=lp_objective,
        objective_unit=analyzed.ir.objective.unit,
        degenerate=degenerate,
        rows=rows[:MAX_ROWS_REPORTED],
        variables=variables[:MAX_ROWS_REPORTED],
        truncated=len(rows) > MAX_ROWS_REPORTED or len(variables) > MAX_ROWS_REPORTED,
    )


def _note(method: Method, lp_objective: float, objective: float | None, degenerate: bool) -> str:
    if method == "lp":
        note = "Exact linear-programming sensitivity from the optimal basis."
    elif method == "fixed_integer":
        note = (
            "The model has integer variables, so the integer decisions were fixed at their "
            "optimal values and the remaining linear program re-solved. The prices describe "
            "the continuous part of the plan for those decisions."
        )
    elif objective is not None and abs(lp_objective - objective) <= 1e-6 * max(1.0, abs(objective)):
        note = (
            "Every variable is integer, so these numbers come from the LP relaxation "
            f"(integrality dropped). It reaches the same optimum ({_num(objective)}), so they "
            "describe the integer model near this solution."
        )
    else:
        note = (
            "Every variable is integer, so these numbers come from the LP relaxation "
            f"(integrality dropped). Its optimum ({_num(lp_objective)}) differs from the "
            "integer optimum"
            + (f" ({_num(objective)})" if objective is not None else "")
            + ", so treat them as indicative only."
        )
    if degenerate:
        note += " The optimum is degenerate: some shadow prices are one valid choice among several."
    return note
