"""Why a model has no optimal solution, and the smallest change that gives it one.

Infeasible models
    1. *Elastic relaxation*: every row gets a violation variable and the total relative
       violation is minimized. Rows that must give way are the first suspects, and the
       solution is a combined fix when no single change is enough.
    2. *Deletion filter*: drop rows one at a time and keep a row only if the rest become
       feasible without it. What remains is an irreducible infeasible subset (IIS): every
       row in it is needed for the conflict, and removing any one of them resolves it.
       Variable bounds and integrality are kept throughout.
    3. *Single-row fixes*: for each row in the conflict, the smallest change to its limit
       that makes the whole model feasible (an elastic solve with only that row relaxed).

Unbounded models
    A primal ray of the LP relaxation: a direction in which every constraint stays
    satisfied while the objective improves without limit.

Everything here is computed; the plain-English summary is a template over those numbers.
"""

from __future__ import annotations

import math
import time
from typing import Literal

import highspy
import numpy as np
from pydantic import BaseModel, Field

from app.analysis.highs_lp import INF, HighsProblem, Status, build_problem, tidy
from app.analysis.links import RowLink, format_amount, format_number, format_row, is_currency
from app.ir.compiler import CompiledModel, RowInstance
from app.ir.validate import AnalyzedModel
from app.solvers.base import DEFAULT_THREADS

BUDGET_S = 3.0  # total time for one diagnosis
MAX_FILTER_ROWS = 400  # beyond this the deletion filter is skipped (elastic result only)
MAX_FIXES = 6


class ConflictRow(BaseModel):
    index: int
    id: str
    key: list[str]
    label: str
    title: str
    expression: str
    sense: str
    rhs: float
    unit: str | None
    tunable_id: str | None
    source_text: str | None


class Fix(BaseModel):
    index: int
    id: str
    label: str
    title: str
    sense: str
    current: float
    required: float
    change: float
    relative: float | None
    unit: str | None
    tunable_id: str | None  # move this slider to `required` to apply the fix
    text: str


class RayStep(BaseModel):
    index: int
    label: str
    title: str
    unit: str | None
    step: float


class Diagnosis(BaseModel):
    kind: Literal["infeasible", "unbounded"]
    summary: str
    conflict: list[ConflictRow] = Field(default_factory=list)
    conflict_complete: bool = True
    fixes: list[Fix] = Field(default_factory=list)  # each alone restores feasibility
    combined_fix: list[Fix] = Field(default_factory=list)  # when no single change is enough
    ray: list[RayStep] = Field(default_factory=list)
    objective_rate: float | None = None  # objective change per step along the ray
    notes: list[str] = Field(default_factory=list)


class _Clock:
    def __init__(self, budget: float) -> None:
        self.deadline = time.monotonic() + budget

    @property
    def left(self) -> float:
        return self.deadline - time.monotonic()


# ---------------------------------------------------------------------------- infeasible


def _feasible(problem: HighsProblem, active: list[int], clock: _Clock) -> bool | None:
    if clock.left <= 0:
        return None
    problem.enable_rows(active)
    status = problem.run(time_limit=clock.left)
    if status == Status.kOptimal:
        return True
    if status == Status.kInfeasible:
        return False
    return None


class _Elastic:
    """The model with violation columns: row i may be relaxed by s_i >= 0 (two for '==')."""

    def __init__(self, compiled: CompiledModel, threads: int) -> None:
        self.compiled = compiled
        self.problem = build_problem(
            compiled, integer=compiled.is_mip, objective=False, threads=threads
        )
        h = self.problem.h
        self.columns: dict[int, list[tuple[int, float]]] = {}
        for row in compiled.rows:
            signs = {"<=": [-1.0], ">=": [1.0]}.get(row.sense, [1.0, -1.0])
            for sign in signs:
                j = h.getNumCol()
                h.addCol(0.0, 0.0, INF, 1, np.array([row.index], dtype=np.int32), np.array([sign]))
                self.columns.setdefault(row.index, []).append((j, sign))
        # Relative violations, so rows in different units are comparable.
        self.weights = {row.index: 1.0 / max(1.0, abs(row.rhs)) for row in compiled.rows}

    def solve(self, rows: list[int], clock: _Clock) -> dict[int, float] | None:
        """Minimum weighted violation with only ``rows`` allowed to give way."""
        if clock.left <= 0:
            return None
        h = self.problem.h
        allowed = set(rows)
        costs: dict[int, float] = {}
        for i, cols in self.columns.items():
            for j, _ in cols:
                h.changeColBounds(j, 0.0, INF if i in allowed else 0.0)
                if i in allowed:
                    costs[j] = self.weights[i] if len(rows) > 1 else 1.0
        self.problem.set_costs(costs)
        if self.problem.run(time_limit=clock.left) != Status.kOptimal:
            return None
        values = h.getSolution().col_value
        shift: dict[int, float] = {}
        for i in allowed:
            # activity = rhs - s for a +1 column, rhs + s for a -1 column
            delta = sum(-sign * values[j] for j, sign in self.columns[i])
            if abs(delta) > 1e-9 * max(1.0, abs(self.compiled.rows[i].rhs)):
                shift[i] = delta
        return shift


def _relax_direction(row: RowInstance, delta: float) -> str:
    if row.sense == "<=":
        return "Raise"
    if row.sense == ">=":
        return "Lower"
    return "Raise" if delta > 0 else "Lower"


def _fix(row: RowInstance, delta: float, links: dict[int, RowLink], compiled: CompiledModel) -> Fix:
    link = links.get(row.index)
    current = link.to_limit(row.rhs) if link else row.rhs
    required = current + delta
    if link and link.tunable.integer and not float(required).is_integer():
        # A whole-number limit must move far enough to cover the fractional requirement.
        required = math.ceil(required - 1e-9) if delta > 0 else math.floor(required + 1e-9)
    required = tidy(required, current)
    change = tidy(required - current, current)
    unit = link.tunable.unit if link else None
    sign = "+" if change > 0 else "−"
    verb = _relax_direction(row, change)
    if is_currency(unit):  # "from $3,600 to $4,320 (+$720)"
        text = (
            f"{verb} {row.title} from {format_amount(current, unit)} to "
            f"{format_amount(required, unit)} ({sign}{format_amount(abs(change), unit)})"
        )
    else:  # "from 160 to 185 hours (+25)"
        text = (
            f"{verb} {row.title} from {format_number(current)} to "
            f"{format_number(required)}{f' {unit}' if unit else ''} "
            f"({sign}{format_number(abs(change))})"
        )
    return Fix(
        index=row.index,
        id=row.constraint_id,
        label=row.label,
        title=row.title,
        sense=row.sense,
        current=current,
        required=required,
        change=change,
        relative=abs(change) / abs(current) if current else None,
        unit=unit,
        tunable_id=link.tunable.id if link else None,
        text=text,
    )


def _conflict_row(
    analyzed: AnalyzedModel, row: RowInstance, links: dict[int, RowLink]
) -> ConflictRow:
    link = links.get(row.index)
    con = analyzed.ir.constraint_by_id(row.constraint_id)
    return ConflictRow(
        index=row.index,
        id=row.constraint_id,
        key=list(row.key),
        label=row.label,
        title=row.title,
        expression=format_row(analyzed.compiled, row),
        sense=row.sense,
        rhs=link.to_limit(row.rhs) if link else row.rhs,
        unit=link.tunable.unit if link else None,
        tunable_id=link.tunable.id if link else None,
        source_text=con.source_text if con else None,
    )


def _lower_first(text: str) -> str:
    """'Total cost' -> 'total cost' mid-sentence; acronyms and names ('ROI') stay."""
    return text[0].lower() + text[1:] if len(text) > 1 and text[1].islower() else text


def _join(items: list[str]) -> str:
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]


def diagnose_infeasible(
    analyzed: AnalyzedModel,
    links: dict[int, RowLink],
    *,
    budget: float = BUDGET_S,
    threads: int = DEFAULT_THREADS,
) -> Diagnosis:
    compiled = analyzed.compiled
    clock = _Clock(budget)
    notes: list[str] = []
    rows = compiled.rows
    all_rows = [r.index for r in rows]

    elastic = _Elastic(compiled, threads)
    combined = elastic.solve(all_rows, clock) or {}

    checker = build_problem(compiled, integer=compiled.is_mip, objective=False, threads=threads)
    conflict = list(all_rows)
    complete = False
    if len(rows) <= MAX_FILTER_ROWS and _feasible(checker, all_rows, clock) is False:
        # Rows the elastic solution did not need to relax are tried first: most go quickly.
        order = sorted(all_rows, key=lambda i: (i in combined, i))
        complete = True
        for i in order:
            trial = [k for k in conflict if k != i]
            outcome = _feasible(checker, trial, clock)
            if outcome is None:
                complete = False
                break
            if outcome is False:
                conflict = trial
    if not complete:
        conflict = sorted(combined) or conflict
        notes.append(
            "The conflict search stopped early (time or size limit); the constraints listed "
            "are the ones the minimal relaxation had to loosen."
        )

    fixes: list[Fix] = []
    for i in conflict:
        shift = elastic.solve([i], clock)
        if shift and i in shift:
            fixes.append(_fix(rows[i], shift[i], links, compiled))
    fixes.sort(key=lambda f: (f.relative is None, f.relative or 0.0, abs(f.change)))
    combined_fix = (
        [_fix(rows[i], d, links, compiled) for i, d in sorted(combined.items())]
        if not fixes
        else []
    )

    conflict_rows = [_conflict_row(analyzed, rows[i], links) for i in conflict]
    titles = [c.title for c in conflict_rows]
    if len(conflict_rows) == 1:
        summary = (
            f"No plan satisfies every constraint: {titles[0]} cannot be met within the "
            "variables' bounds."
        )
    else:
        summary = (
            f"No plan satisfies every constraint. These {len(conflict_rows)} constraints cannot "
            f"all hold at once: {_join(titles)}."
        )
    if fixes:
        first = fixes[0].text
        summary += f" The smallest single change that fixes it: {first[0].lower()}{first[1:]}."
    elif combined_fix:
        summary += (
            " No single change is enough; loosening these together works: "
            + "; ".join(f.text[0].lower() + f.text[1:] for f in combined_fix)
            + "."
        )
    return Diagnosis(
        kind="infeasible",
        summary=summary,
        conflict=conflict_rows,
        conflict_complete=complete,
        fixes=fixes[:MAX_FIXES],
        combined_fix=combined_fix[:MAX_FIXES],
        notes=notes,
    )


# ----------------------------------------------------------------------------- unbounded


def resolve_ambiguous(
    analyzed: AnalyzedModel, *, budget: float = BUDGET_S, threads: int = DEFAULT_THREADS
) -> str | None:
    """For an 'infeasible or unbounded' verdict: 'infeasible', 'unbounded' or None."""
    checker = build_problem(
        analyzed.compiled, integer=analyzed.compiled.is_mip, objective=False, threads=threads
    )
    outcome = _feasible(checker, [r.index for r in analyzed.compiled.rows], _Clock(budget))
    if outcome is None:
        return None
    return "unbounded" if outcome else "infeasible"


def diagnose_unbounded(
    analyzed: AnalyzedModel, *, budget: float = BUDGET_S, threads: int = DEFAULT_THREADS
) -> Diagnosis | None:
    compiled = analyzed.compiled
    problem = build_problem(compiled, integer=False, presolve=False, threads=threads)
    status = problem.run(time_limit=budget)
    if status not in (Status.kUnbounded, Status.kUnboundedOrInfeasible):
        return None
    ray_status, has_ray, ray = problem.h.getPrimalRay()
    if ray_status != highspy.HighsStatus.kOk or not has_ray:
        return None
    biggest = max((abs(float(d)) for d in ray[: len(compiled.variables)]), default=0.0)
    if biggest <= 0:
        return None
    steps = [
        RayStep(
            index=v.index,
            label=v.label,
            title=v.title,
            unit=v.unit,
            step=tidy(float(ray[v.index]) / biggest),
        )
        for v in compiled.variables
        if abs(float(ray[v.index])) > 1e-9 * biggest
    ]
    rate = tidy(sum(compiled.objective.get(s.index, 0.0) * s.step for s in steps))
    ir = analyzed.ir
    name = ir.objective.name
    grows = "increase" if compiled.sense == "maximize" else "decrease"
    amount = format_amount(abs(rate), ir.objective.unit)
    effect = f"adds {amount} to" if rate > 0 else f"takes {amount} off"
    shown = steps[:4]
    up = [s.title for s in shown if s.step > 0]
    down = [s.title for s in shown if s.step < 0]
    more = [f"{len(steps) - 4} more"] if len(steps) > 4 else []
    if up and down:
        moving = f"increasing {_join(up)} while decreasing {_join(down + more)}"
    else:
        moving = f"{'increasing' if up else 'decreasing'} {_join((up or down) + more)}"
    inline = _lower_first(name)
    if len(steps) == 1:
        how = f"{moving} never violates a constraint, and each extra unit {effect} {inline}"
    else:
        ratio = " : ".join(format_number(abs(s.step)) for s in shown)
        how = (
            f"{moving} together (in the ratio {ratio}) never violates a constraint, and each "
            f"step {effect} {inline}"
        )
    summary = (
        f"{name} can {grows} without limit: {how}. The description probably leaves out a "
        f"limit on {_join([s.title for s in steps[:3]])}, such as a capacity, budget or "
        "demand cap."
    )
    return Diagnosis(kind="unbounded", summary=summary, ray=steps, objective_rate=rate)
