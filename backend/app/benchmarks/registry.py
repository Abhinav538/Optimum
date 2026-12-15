"""Benchmark problems: natural-language prompt + gold IR + known optimum."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

PROBLEMS_DIR = Path(__file__).parent / "problems"


class Expected(BaseModel):
    status: str  # optimal | infeasible | unbounded (after entering `inputs`, if any)
    objective: float | None = None
    values: dict[str, float] = Field(
        default_factory=dict
    )  # instance label -> value (unique optima only)
    reference: str = ""  # where the known optimum comes from
    # Numbers the prompt deliberately leaves out: the formulation must ask for them (never
    # invent them). `inputs` are the values a user then enters, in the order they are asked.
    needs_input: list[str] = Field(default_factory=list)  # parameter names in the gold model
    inputs: list[float] = Field(default_factory=list)


class BenchmarkProblem(BaseModel):
    id: str
    title: str
    category: str
    tags: list[str] = Field(default_factory=list)
    prompt: str
    expected: Expected
    ir: dict[str, Any]


@lru_cache(maxsize=1)
def load_problems() -> tuple[BenchmarkProblem, ...]:
    problems = [
        BenchmarkProblem.model_validate(json.loads(path.read_text()))
        for path in sorted(PROBLEMS_DIR.glob("*.json"))
    ]
    order = {p: i for i, p in enumerate(_DISPLAY_ORDER)}
    return tuple(sorted(problems, key=lambda p: (order.get(p.id, len(order)), p.id)))


def get_problem(problem_id: str) -> BenchmarkProblem:
    for problem in load_problems():
        if problem.id == problem_id:
            return problem
    raise KeyError(problem_id)


def find_problem_by_prompt(prompt: str) -> BenchmarkProblem | None:
    """The benchmark whose prompt matches (ignoring case and whitespace), if any."""
    wanted = " ".join(prompt.split()).casefold()
    return next(
        (p for p in load_problems() if " ".join(p.prompt.split()).casefold() == wanted), None
    )


def with_inputs(
    ir: dict[str, Any], needed: list[tuple[str, list[str]]], values: list[float]
) -> dict[str, Any]:
    """A copy of ``ir`` with the asked-for numbers filled in, as a user would in the UI."""
    out: dict[str, Any] = json.loads(json.dumps(ir))
    for (param, key), value in zip(needed, values, strict=True):
        target = next(p for p in out["parameters"] if p["name"] == param)
        if key:
            target.setdefault("entries", []).append({"key": key, "value": value})
        else:
            target["value"] = value
    return out


_DISPLAY_ORDER = [
    "product_mix",
    "missing_labor",
    "toy_workshop",
    "diet",
    "transportation",
    "assignment",
    "knapsack",
    "blending",
    "production_planning",
    "shift_scheduling",
    "facility_location",
    "capital_budgeting",
    "portfolio",
    "infeasible_production",
    "unbounded_promotion",
]
