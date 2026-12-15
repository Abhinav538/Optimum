"""Sensitivity, infeasibility and unboundedness analyses (app/analysis)."""

from __future__ import annotations

import copy
from typing import Any

import highspy
import numpy as np
import pytest

from app.analysis.diagnosis import diagnose_infeasible, diagnose_unbounded, resolve_ambiguous
from app.analysis.highs_lp import build_problem, new_highs
from app.analysis.links import format_amount, row_links
from app.analysis.sensitivity import compute_sensitivity
from app.benchmarks.registry import get_problem
from app.ir.validate import AnalyzedModel, Limits
from app.pipeline import prepare, solve_model
from app.solvers import registry
from app.solvers.base import SolveOptions, SolveStatus
from tests.conftest import minimal_ir


def _prepared(ir: dict[str, Any]) -> tuple[AnalyzedModel, Any]:
    _, report, analyzed, tunables, _ = prepare(ir, None, source_text=None, limits=Limits())
    assert analyzed is not None, [i.message for i in report.issues]
    return analyzed, tunables


def _sensitivity(ir: dict[str, Any]):  # type: ignore[no-untyped-def]
    analyzed, tunables = _prepared(ir)
    solved = registry.solve(analyzed, SolveOptions())
    report = compute_sensitivity(analyzed, solved, row_links(analyzed, tunables))
    assert report is not None
    return report


def _rows(report: Any) -> dict[str, Any]:
    return {r.label: r for r in report.rows}


def _vars(report: Any) -> dict[str, Any]:
    return {v.label: v for v in report.variables}


def _infeasible_mix(min_a: float = 70, min_b: float = 30, integer: bool = True) -> dict[str, Any]:
    """The reference product mix plus minimum production levels the labor cannot cover
    (2 * 70 + 30 = 170 hours > 160), while capacity is just enough (70 + 30 = 100)."""
    ir = copy.deepcopy(get_problem("product_mix").ir)
    ir["parameters"] += [
        {"name": "min_a", "label": "Minimum Product A", "unit": "units", "value": min_a},
        {"name": "min_b", "label": "Minimum Product B", "unit": "units", "value": min_b},
    ]
    ir["constraints"] += [
        {"id": "min_a_req", "name": "Minimum Product A", "lhs": "x", "sense": ">=", "rhs": "min_a"},
        {"id": "min_b_req", "name": "Minimum Product B", "lhs": "y", "sense": ">=", "rhs": "min_b"},
    ]
    if not integer:
        for v in ir["variables"]:
            v["domain"] = "continuous"
    return ir


# ------------------------------------------------------------------------- conventions


@pytest.mark.parametrize("sense", ["min", "max"])
def test_highs_duals_are_objective_change_per_unit_of_rhs(sense: str) -> None:
    """The analyses rely on HiGHS reporting d(objective)/d(rhs) in both senses."""

    def solve(rhs: float) -> tuple[float, float]:
        h = new_highs()
        inf = highspy.kHighsInf
        h.addVars(2, np.zeros(2), np.full(2, inf))
        h.changeColsCost(2, np.arange(2, dtype=np.int32), np.array([2.0, 3.0]))
        rows = np.array([0, 1], dtype=np.int32)
        if sense == "min":  # min 2x + 3y, x + y >= rhs, x <= 6
            h.addRow(rhs, inf, 2, rows, np.array([1.0, 1.0]))
            h.addRow(-inf, 6.0, 1, np.array([0], dtype=np.int32), np.array([1.0]))
        else:  # max 2x + 3y, x + y <= rhs, y <= 6
            h.addRow(-inf, rhs, 2, rows, np.array([1.0, 1.0]))
            h.addRow(-inf, 6.0, 1, np.array([1], dtype=np.int32), np.array([1.0]))
            h.changeObjectiveSense(highspy.ObjSense.kMaximize)
        h.run()
        return h.getInfo().objective_function_value, h.getSolution().row_dual[0]

    obj, dual = solve(10.0)
    bumped, _ = solve(11.0)
    assert dual == pytest.approx(bumped - obj)


# ------------------------------------------------------------------------- sensitivity


def test_reference_example_sensitivity_matches_hand_calculation() -> None:
    report = _sensitivity(get_problem("product_mix").ir)
    assert report.method == "lp_relaxation"  # x and y are integer
    assert "same optimum (3,600)" in report.note
    rows, variables = _rows(report), _vars(report)
    # One more unit of capacity is worth $20, one more labor hour $10 ...
    assert rows["capacity"].shadow_price == 20
    assert rows["labor"].shadow_price == 10
    # ... while the limit stays in these ranges (reported in the sliders' own units).
    assert (rows["capacity"].rhs_lower, rows["capacity"].rhs_upper) == (80, 160)
    assert (rows["labor"].rhs_lower, rows["labor"].rhs_upper) == (100, 200)
    assert rows["labor"].unit == "hours"
    assert rows["labor"].tunable_id == "param:labor_hours"
    assert rows["labor"].expression == "2x + y ≤ 160"
    # The plan (60, 40) stays optimal for profits per unit in these ranges.
    assert (variables["x"].cost_lower, variables["x"].cost_upper) == (30, 60)
    assert (variables["y"].cost_lower, variables["y"].cost_upper) == (20, 40)


def test_transportation_lp_sensitivity() -> None:
    report = _sensitivity(get_problem("transportation").ir)
    assert report.method == "lp"
    rows, variables = _rows(report), _vars(report)
    assert rows["demand_met[New York]"].shadow_price == 225
    assert rows["demand_met[Topeka]"].shadow_price == 126
    slack = rows["supply_limit[San Diego]"]
    assert not slack.binding and slack.shadow_price == 0
    assert (slack.rhs_lower, slack.rhs_upper) == (550, None)  # free until it reaches use
    unused = variables["ship[Seattle, Topeka]"]
    assert unused.value == 0 and unused.reduced_cost == 36  # each forced case costs 36 more
    assert unused.cost_lower == 126 and unused.cost_upper is None


def test_relaxation_gap_is_flagged() -> None:
    ir = minimal_ir(
        variables=[
            {"name": "x", "label": "X", "domain": "integer"},
            {"name": "y", "label": "Y", "domain": "integer"},
        ],
        parameters=[{"name": "cap", "label": "Capacity", "value": 3}],
        constraints=[
            {"id": "cap_limit", "name": "Capacity", "lhs": "2*x + 2*y", "sense": "<=", "rhs": "cap"}
        ],
        objective={"sense": "maximize", "name": "Value", "expression": "x + y"},
    )
    report = _sensitivity(ir)
    assert report.method == "lp_relaxation"
    assert report.objective == 1.5
    assert "indicative only" in report.note


def test_mixed_integer_models_fix_the_integer_decisions() -> None:
    ir = minimal_ir(
        variables=[
            {"name": "open", "label": "Open", "domain": "binary"},
            {"name": "make", "label": "Make", "unit": "units"},
        ],
        parameters=[{"name": "cap", "label": "Capacity", "unit": "units", "value": 10}],
        constraints=[
            {"id": "cap_limit", "name": "Capacity", "lhs": "make", "sense": "<=", "rhs": "cap"},
            {
                "id": "link",
                "name": "Only if open",
                "lhs": "make - 20*open",
                "sense": "<=",
                "rhs": "0",
            },
        ],
        objective={"sense": "maximize", "name": "Value", "expression": "5*make - 30*open"},
    )
    report = _sensitivity(ir)
    assert report.method == "fixed_integer"
    variables = _vars(report)
    assert variables["open"].fixed and variables["open"].value == 1
    assert variables["open"].cost_lower is None
    assert _rows(report)["cap_limit"].shadow_price == 5


def test_linked_limits_account_for_constants_on_the_left() -> None:
    ir = minimal_ir(
        constraints=[
            {"id": "cap_limit", "name": "Capacity", "lhs": "x + y + 2", "sense": "<=", "rhs": "cap"}
        ]
    )
    row = _rows(_sensitivity(ir))["cap_limit"]
    assert row.rhs == 10  # the slider's number, not the row's 8
    assert row.activity == 10
    assert row.shadow_price == 3


# --------------------------------------------------------------------------- infeasible


@pytest.mark.parametrize("integer", [True, False])
def test_infeasible_model_gets_an_irreducible_conflict_and_fixes(integer: bool) -> None:
    analyzed, tunables = _prepared(_infeasible_mix(integer=integer))
    links = row_links(analyzed, tunables)
    diagnosis = diagnose_infeasible(analyzed, links)

    assert diagnosis.kind == "infeasible" and diagnosis.conflict_complete
    assert {c.id for c in diagnosis.conflict} == {"labor", "min_a_req", "min_b_req"}
    # Irreducible: removing any one of the conflicting rows makes the rest feasible.
    checker = build_problem(analyzed.compiled, integer=integer, objective=False)
    conflict = [c.index for c in diagnosis.conflict]
    for drop in conflict:
        checker.enable_rows([i for i in conflict if i != drop])
        assert checker.run() == highspy.HighsModelStatus.kOptimal

    texts = [f.text for f in diagnosis.fixes]
    assert texts == [
        "Raise Available labor from 160 to 170 hours (+10)",
        "Lower Minimum Product A from 70 to 65 units (−5)",
        "Lower Minimum Product B from 30 to 20 units (−10)",
    ]
    assert diagnosis.fixes[0].tunable_id == "param:labor_hours"
    assert "smallest single change that fixes it: raise Available labor" in diagnosis.summary

    # Applying the smallest fix really makes the model feasible.
    fixed = solve_model(_infeasible_mix(integer=integer), overrides={"param:labor_hours": 170})
    assert fixed.solution is not None and fixed.solution.status == "optimal"


def test_independent_conflicts_need_a_combined_fix() -> None:
    ir = minimal_ir(
        parameters=[
            {"name": "cap", "label": "Capacity", "value": 10},
            {"name": "need_x", "label": "Need X", "value": 5},
            {"name": "need_y", "label": "Need Y", "value": 5},
        ],
        variables=[
            {"name": "x", "label": "X", "upper_bound": 3},
            {"name": "y", "label": "Y", "upper_bound": 3},
        ],
        constraints=[
            {"id": "x_need", "name": "X requirement", "lhs": "x", "sense": ">=", "rhs": "need_x"},
            {"id": "y_need", "name": "Y requirement", "lhs": "y", "sense": ">=", "rhs": "need_y"},
        ],
    )
    analyzed, tunables = _prepared(ir)
    diagnosis = diagnose_infeasible(analyzed, row_links(analyzed, tunables))
    assert diagnosis.fixes == []  # each requirement conflicts with its own bound
    assert len(diagnosis.conflict) == 1  # one irreducible subset is reported
    assert {f.id for f in diagnosis.combined_fix} == {"x_need", "y_need"}
    assert all(f.required == 3 for f in diagnosis.combined_fix)
    assert "No single change is enough" in diagnosis.summary


def test_pipeline_attaches_the_diagnosis() -> None:
    result = solve_model(_infeasible_mix())
    assert result.solution is not None and result.solution.status == "infeasible"
    assert result.diagnosis is not None and result.diagnosis.kind == "infeasible"
    assert result.sensitivity is None


# ---------------------------------------------------------------------------- unbounded


def _unbounded_mix(integer: bool = True) -> dict[str, Any]:
    ir = copy.deepcopy(get_problem("product_mix").ir)
    ir["constraints"] = [
        {"id": "min_b", "name": "Minimum Product B", "lhs": "y", "sense": ">=", "rhs": "10"}
    ]
    if not integer:
        for v in ir["variables"]:
            v["domain"] = "continuous"
    return ir


def test_unbounded_model_gets_a_ray_and_a_likely_cause() -> None:
    analyzed, _ = _prepared(_unbounded_mix(integer=False))
    diagnosis = diagnose_unbounded(analyzed)
    assert diagnosis is not None and diagnosis.kind == "unbounded"
    assert [(s.label, s.step) for s in diagnosis.ray] == [("x", 1.0)]
    assert diagnosis.objective_rate == 40
    assert diagnosis.summary.startswith(
        "Profit can increase without limit: increasing Product A never violates a "
        "constraint, and each extra unit adds $40 to profit."
    )


def test_ambiguous_verdict_is_resolved_for_integer_models() -> None:
    analyzed, _ = _prepared(_unbounded_mix(integer=True))
    assert resolve_ambiguous(analyzed) == "unbounded"
    result = solve_model(_unbounded_mix(integer=True))
    assert result.solution is not None
    assert result.solution.status == SolveStatus.UNBOUNDED.value
    assert any("feasibility check" in n for n in result.solution.notes)
    assert result.diagnosis is not None and result.diagnosis.kind == "unbounded"


def test_the_verdict_is_settled_even_without_analyses() -> None:
    # The benchmark runners solve with analyses off; they must still see "unbounded".
    result = solve_model(_unbounded_mix(integer=True), analyses=False)
    assert result.solution is not None
    assert result.solution.status == SolveStatus.UNBOUNDED.value
    assert result.diagnosis is None


def test_a_failing_settle_keeps_the_solvers_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*_: Any, **__: Any) -> None:
        raise RuntimeError("settle bug")

    monkeypatch.setattr("app.pipeline.resolve_ambiguous", boom)
    result = solve_model(_unbounded_mix(integer=True))
    assert result.solution is not None
    assert result.solution.status == SolveStatus.INFEASIBLE_OR_UNBOUNDED.value


def test_a_failing_analysis_does_not_lose_the_solution(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*_: Any, **__: Any) -> None:
        raise RuntimeError("analysis bug")

    monkeypatch.setattr("app.pipeline.compute_sensitivity", boom)
    result = solve_model(get_problem("product_mix").ir)
    assert result.solution is not None and result.solution.objective == 3600
    assert result.sensitivity is None


def test_format_amount() -> None:
    assert format_amount(3600, "$") == "$3,600"
    assert format_amount(-12.5, "$") == "-$12.50"
    assert format_amount(34187.5, "$") == "$34,187.50"
    assert format_amount(0.125, "$") == "$0.125"
    assert format_amount(40, "hours") == "40 hours"
    assert format_amount(2, None) == "2"
