"""Grading: does a model of a benchmark prompt reach the benchmark's known optimum?

One definition of "correct", shared by ``optimum-bench``, the LLM runner and the Benchmarks
page. Grading solves the model with the app's own pipeline: it is deterministic and makes no
API calls. A model graded here may come from anywhere (the reference, a recorded Claude answer,
a browser), so it goes through the same validation as any other model.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from app.benchmarks.registry import BenchmarkProblem, with_inputs
from app.ir.validate import Limits
from app.pipeline import ModelResult, solve_model
from app.solvers.base import DEFAULT_THREADS


@dataclass
class Grade:
    ok: bool
    detail: str  # one line: why it passed or failed
    status: str | None = None  # the solver status, after any asked-for numbers were entered
    objective: float | None = None
    solver: str | None = None
    solve_time_ms: float | None = None
    problem_class: str | None = None  # LP | MILP | IP | BIP
    variables: int | None = None
    constraints: int | None = None


def grade_model(
    problem: BenchmarkProblem,
    ir: dict[str, Any],
    *,
    limits: Limits | None = None,
    threads: int = DEFAULT_THREADS,
) -> Grade:
    """Solve ``ir`` (entering the benchmark's inputs when it asks for them) and compare."""
    expected = problem.expected

    def solve(model: dict[str, Any]) -> ModelResult:
        return solve_model(
            model, source_text=problem.prompt, limits=limits, threads=threads, analyses=False
        )

    result = solve(ir)
    needed = result.validation.needs_input
    if expected.needs_input:
        # The prompt leaves numbers out on purpose: the model must ask for them, not guess.
        if len(needed) != len(expected.inputs):
            asked = ", ".join(n.label for n in needed) or "nothing"
            return Grade(False, f"asked for {asked}; expected {len(expected.inputs)} question(s)")
        result = solve(with_inputs(ir, [(n.param, n.key) for n in needed], expected.inputs))
    elif needed:
        asked = ", ".join(n.label for n in needed)
        return Grade(False, f"asked for numbers the prompt gives: {asked}")

    stats = result.validation.stats
    size: dict[str, Any] = (
        {
            "problem_class": stats.problem_class,
            "variables": stats.variables,
            "constraints": stats.constraints,
        }
        if stats
        else {}
    )
    solution = result.solution
    if solution is None:
        errors = result.validation.errors[:2]
        why = "; ".join(i.message for i in errors) or "the model could not be solved"
        return Grade(False, f"invalid model: {why}", **size)

    found = {
        "status": solution.status,
        "objective": solution.objective,
        "solver": solution.solver_name,
        "solve_time_ms": solution.solve_time_ms,
        **size,
    }
    if solution.status != expected.status:
        return Grade(False, f"status {solution.status}, expected {expected.status}", **found)
    if expected.objective is not None and not matches(solution.objective, expected.objective):
        got = "none" if solution.objective is None else f"{solution.objective:g}"
        return Grade(False, f"objective {got}, expected {expected.objective:g}", **found)
    if expected.objective is not None:
        return Grade(True, "matches the known optimum", **found)
    return Grade(True, f"{expected.status}, as expected", **found)


def matches(objective: float | None, expected: float) -> bool:
    return objective is not None and math.isclose(objective, expected, rel_tol=1e-6, abs_tol=1e-6)
