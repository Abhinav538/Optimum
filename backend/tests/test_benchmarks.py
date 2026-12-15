"""Deterministic benchmark checks: gold IR -> validate -> build -> solve -> known optimum.

No API calls; these run in CI. (The LLM benchmark, which formulates each prompt with Claude,
lives behind the ``llm`` marker.)
"""

from __future__ import annotations

import math

import numpy as np
import pytest

from app.benchmarks.registry import BenchmarkProblem, load_problems, with_inputs
from app.ir.validate import Limits
from app.pipeline import prepare, solve_model

PROBLEMS = list(load_problems())


def _close(a: float, b: float, rel: float = 1e-6, abs_: float = 1e-6) -> bool:
    return math.isclose(a, b, rel_tol=rel, abs_tol=abs_)


@pytest.mark.parametrize("problem", PROBLEMS, ids=[p.id for p in PROBLEMS])
def test_gold_model_reaches_known_optimum(problem: BenchmarkProblem) -> None:
    expected = problem.expected
    ir = problem.ir
    if expected.needs_input:
        # The prompt leaves numbers out on purpose: the model must ask for exactly those.
        first = solve_model(ir, source_text=problem.prompt)
        assert first.solution is None
        assert [n.param for n in first.validation.needs_input] == expected.needs_input
        assert not first.validation.blocking_errors, first.validation.blocking_errors
        assert first.latex is not None  # the formulation is shown with the gaps boxed
        needed = [(n.param, n.key) for n in first.validation.needs_input]
        ir = with_inputs(ir, needed, expected.inputs)
    result = solve_model(ir, source_text=problem.prompt)
    errors = [i for i in result.validation.issues if i.severity == "error"]
    assert not errors, errors
    assert result.solution is not None
    assert result.solution.status == expected.status
    if expected.objective is not None:
        assert result.solution.objective is not None
        assert _close(result.solution.objective, expected.objective), (
            result.solution.objective,
            expected.objective,
        )
    values = {v.label: v.value for v in result.solution.variables}
    for label, value in expected.values.items():
        assert label in values, f"{label} is not a variable instance"
        actual = values[label]
        assert actual is not None, f"{label} has no value"
        assert _close(actual, value, abs_=1e-6), (label, actual, value)


@pytest.mark.parametrize("problem", PROBLEMS, ids=[p.id for p in PROBLEMS])
def test_gold_model_is_grounded_in_its_prompt(problem: BenchmarkProblem) -> None:
    """Every quoted source phrase must actually occur in the prompt (no invented quotes)."""
    result = solve_model(problem.ir, source_text=problem.prompt, analyses=False)
    codes = {i.code for i in result.validation.issues}
    assert "SOURCE_NOT_FOUND" not in codes
    assert problem.id and problem.title and problem.prompt.strip()


BINARY = [
    p
    for p in PROBLEMS
    if not p.expected.needs_input
    and (analyzed := prepare(p.ir, None, source_text=None, limits=Limits())[2]) is not None
    and analyzed.compiled.problem_class == "BIP"
]


@pytest.mark.parametrize("problem", BINARY, ids=[p.id for p in BINARY])
def test_binary_benchmarks_match_exhaustive_search(problem: BenchmarkProblem) -> None:
    """Every 0/1 plan, checked against the compiled rows with plain arithmetic: no solver."""
    analyzed = prepare(problem.ir, None, source_text=None, limits=Limits())[2]
    assert analyzed is not None
    compiled = analyzed.compiled
    n = len(compiled.variables)
    assert n <= 20, "too many plans to enumerate"
    plans = (np.arange(2**n)[:, None] >> np.arange(n)) & 1  # every 0/1 vector, one per row
    feasible = np.ones(len(plans), dtype=bool)
    for row in compiled.rows:
        coefs = np.zeros(n)
        for j, c in row.coefs.items():
            coefs[j] = c
        activity = plans @ coefs
        if row.sense == "<=":
            feasible &= activity <= row.rhs + 1e-9
        elif row.sense == ">=":
            feasible &= activity >= row.rhs - 1e-9
        else:
            feasible &= np.abs(activity - row.rhs) <= 1e-9
    weights = np.zeros(n)
    for j, c in compiled.objective.items():
        weights[j] = c
    objective = plans @ weights + compiled.objective_constant
    objective[~feasible] = -np.inf if compiled.sense == "maximize" else np.inf
    best = objective.max() if compiled.sense == "maximize" else objective.min()
    assert _close(float(best), problem.expected.objective or 0.0)
    winners = np.flatnonzero(np.isclose(objective, best))
    assert len(winners) == 1, "the expected values assume a unique optimum"
    plan = {v.label: int(plans[winners[0], v.index]) for v in compiled.variables}
    for label, value in problem.expected.values.items():
        assert plan[label] == value, label
