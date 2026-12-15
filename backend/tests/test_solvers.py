"""The OR-Tools backends (GLOP, CP-SAT) and the Auto policy.

Every benchmark is solved by each alternative that fits its model class and must reach the same
answer as HiGHS. A solver that does not fit is refused with a reason instead of being run.
"""

from __future__ import annotations

import math
from typing import Any

import pytest

from app.benchmarks.registry import BenchmarkProblem, load_problems
from app.ir.compiler import sense_holds
from app.pipeline import ModelResult, solve_model
from app.solvers import registry
from app.solvers.base import SolveOptions, SolverUnavailableError, SolveStatus
from tests.conftest import analyzed, indexed_ir, minimal_ir, ready_ir

PROBLEMS = list(load_problems())
FITS = {"glop": {"LP"}, "cpsat": {"IP", "BIP"}}


def _issue_codes(result: ModelResult) -> list[str]:
    return [i.code for i in result.validation.issues]


@pytest.mark.parametrize("solver", ["glop", "cpsat"])
@pytest.mark.parametrize("problem", PROBLEMS, ids=[p.id for p in PROBLEMS])
def test_alternative_solvers_agree_with_the_benchmarks(
    problem: BenchmarkProblem, solver: str
) -> None:
    ir = ready_ir(problem)
    problem_class = analyzed(ir).compiled.problem_class
    result = solve_model(ir, solver=solver, analyses=False)
    if problem_class not in FITS[solver]:
        assert result.solution is None
        assert "SOLVER_UNAVAILABLE" in _issue_codes(result)
        return
    assert result.solution is not None, _issue_codes(result)
    assert result.solution.solver_id == solver
    assert result.solution.status == problem.expected.status
    if problem.expected.objective is not None:
        assert result.solution.objective is not None
        assert math.isclose(result.solution.objective, problem.expected.objective, rel_tol=1e-6)
    # Some benchmarks have several optimal plans (transportation does), so compare the
    # objective and check that the plan is feasible rather than expecting HiGHS's plan.
    for row in result.solution.constraints:
        if row.activity is not None:  # no plan for an infeasible or unbounded model
            tol = 1e-6 * max(1.0, abs(row.rhs))
            assert sense_holds(row.activity, row.sense, row.rhs, tol), row
    assert not any(note.startswith("Solver tolerance") for note in result.solution.notes)


def test_cpsat_finds_the_reference_plan() -> None:
    reference = next(p for p in PROBLEMS if p.id == "product_mix")
    result = solve_model(reference.ir, solver="cpsat")
    assert result.solution is not None
    assert result.solution.objective == 3600
    assert {v.label: v.value for v in result.solution.variables} == {"x": 60, "y": 40}
    assert result.solution.mip_gap == 0


def test_catalog_lists_highs_and_the_or_tools_alternatives() -> None:
    by_id = {s.id: s for s in registry.catalog()}
    assert list(by_id) == ["highs", "glop", "cpsat"]
    assert all(s.available for s in by_id.values())
    assert by_id["highs"].handles == ["LP", "MILP", "IP", "BIP"]
    assert by_id["glop"].handles == ["LP"]
    assert by_id["cpsat"].handles == ["IP", "BIP"]
    assert by_id["glop"].name.startswith("GLOP ") and by_id["glop"].name.endswith("(OR-Tools)")


def test_auto_always_picks_highs_and_says_what_else_fits() -> None:
    lp = analyzed(indexed_ir()).compiled
    ip = analyzed(minimal_ir(variables=_vars("integer", "integer"))).compiled
    mixed = analyzed(minimal_ir(variables=_vars("integer", "continuous"))).compiled
    assert registry.choose(lp, "auto") == (
        "highs",
        "Auto: continuous linear program, solved with HiGHS simplex (GLOP also fits).",
    )
    assert registry.choose(ip, "auto")[0] == "highs"
    assert "CP-SAT also fits" in registry.choose(ip, "auto")[1]
    assert registry.choose(mixed, "auto") == (
        "highs",
        "Auto: mixed-integer model, solved with HiGHS branch-and-cut.",
    )
    assert registry.choose(lp, "glop") == ("glop", "Selected manually.")
    with pytest.raises(SolverUnavailableError, match="Unknown solver 'gurobi'"):
        registry.choose(lp, "gurobi")


def test_a_solver_that_does_not_fit_is_refused_with_its_reason() -> None:
    integer_model = minimal_ir(variables=_vars("integer", "integer"))
    result = solve_model(integer_model, solver="glop")
    assert result.solution is None
    assert result.validation.ok is False
    (issue,) = [i for i in result.validation.issues if i.code == "SOLVER_UNAVAILABLE"]
    assert issue.path == "/solver"
    assert "GLOP solves linear programs only" in issue.message

    with pytest.raises(SolverUnavailableError, match="every variable to be integer"):
        registry.solve(analyzed(minimal_ir()), SolveOptions(solver="cpsat"))


def test_mixed_integer_models_fit_neither_alternative() -> None:
    mixed = minimal_ir(variables=_vars("integer", "continuous"))
    for solver in ("glop", "cpsat"):
        assert "SOLVER_UNAVAILABLE" in _issue_codes(solve_model(mixed, solver=solver))
    assert solve_model(mixed).solution is not None


def test_glop_reports_an_unbounded_lp_as_unbounded() -> None:
    """GLOP alone calls this infeasible; the objective-free re-solve corrects it."""
    ir = _unbounded(minimal_ir())
    result = registry.solve(analyzed(ir), SolveOptions(solver="glop"))
    assert result.status is SolveStatus.UNBOUNDED
    assert result.values is None
    assert any("second solve without the objective" in note for note in result.notes)


def test_cpsat_reports_an_unbounded_integer_model_as_unbounded() -> None:
    ir = _unbounded(minimal_ir(variables=_vars("integer", "integer")))
    result = registry.solve(analyzed(ir), SolveOptions(solver="cpsat"))
    assert result.status is SolveStatus.UNBOUNDED


@pytest.mark.parametrize("solver", ["glop", "cpsat"])
def test_infeasible_models_stay_infeasible_without_a_note(solver: str) -> None:
    domain = "continuous" if solver == "glop" else "integer"
    ir = minimal_ir(variables=_vars(domain, domain))
    ir["constraints"].append(
        {"id": "too_much", "name": "Too much", "lhs": "x + y", "sense": ">=", "rhs": "20"}
    )
    result = registry.solve(analyzed(ir), SolveOptions(solver=solver))
    assert result.status is SolveStatus.INFEASIBLE
    assert result.notes == []


def test_cpsat_handles_fractional_coefficients() -> None:
    """CP-SAT works on integers; OR-Tools scales the 0.5 / 0.25 / 10.3 coefficients itself."""
    ir = minimal_ir(
        variables=_vars("integer", "integer"),
        objective={"sense": "maximize", "name": "Value", "expression": "1.5*x + y"},
        constraints=[
            {"id": "mix", "name": "Mix", "lhs": "0.5*x + 0.25*y", "sense": "<=", "rhs": "10.3"}
        ],
    )
    result = registry.solve(analyzed(ir), SolveOptions(solver="cpsat"))
    highs = registry.solve(analyzed(ir), SolveOptions(solver="highs"))
    assert result.status is SolveStatus.OPTIMAL
    assert result.objective == highs.objective == 41
    assert result.mip_gap is not None and result.mip_gap <= 1e-6


def test_glop_matches_highs_on_a_fractional_lp() -> None:
    ir = minimal_ir(
        objective={"sense": "maximize", "name": "Value", "expression": "1.5*x + y"},
        constraints=[
            {"id": "mix", "name": "Mix", "lhs": "0.5*x + 0.25*y", "sense": "<=", "rhs": "10.3"},
            {"id": "cap", "name": "Cap", "lhs": "y", "sense": "<=", "rhs": "7"},
        ],
    )
    glop = registry.solve(analyzed(ir), SolveOptions(solver="glop"))
    highs = registry.solve(analyzed(ir), SolveOptions(solver="highs"))
    assert glop.status is SolveStatus.OPTIMAL
    assert glop.objective is not None and highs.objective is not None
    assert math.isclose(glop.objective, highs.objective, rel_tol=1e-9)
    assert glop.mip_gap is None  # an LP has no gap to report


def test_sensitivity_still_comes_from_highs_after_another_solver() -> None:
    """The analyses use HiGHS directly, so picking GLOP does not lose the shadow prices."""
    result = solve_model(indexed_ir(), solver="glop")
    assert result.solution is not None and result.solution.solver_id == "glop"
    assert result.sensitivity is not None
    assert result.sensitivity.rows


def _vars(x_domain: str, y_domain: str) -> list[dict[str, Any]]:
    return [
        {"name": "x", "label": "X", "unit": "units", "domain": x_domain},
        {"name": "y", "label": "Y", "unit": "units", "domain": y_domain},
    ]


def _unbounded(ir: dict[str, Any]) -> dict[str, Any]:
    """Replace the capacity row with x - y <= cap, which leaves x + y free to grow."""
    ir["constraints"] = [
        {"id": "gap", "name": "Gap", "lhs": "x - y", "sense": "<=", "rhs": "cap"},
    ]
    return ir
