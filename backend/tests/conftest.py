from __future__ import annotations

import copy
import os
from typing import Any

# Tests never reach the Anthropic API by accident: environment variables take precedence over
# backend/.env, so any key there is hidden. Tests marked `llm` opt in explicitly.
os.environ["ANTHROPIC_API_KEY"] = ""
os.environ["DEMO_MODE"] = "false"

import pytest

from app.benchmarks.registry import BenchmarkProblem, get_problem, load_problems, with_inputs
from app.ir.validate import AnalyzedModel, analyze_ir


@pytest.fixture
def product_mix() -> BenchmarkProblem:
    return get_problem("product_mix")


@pytest.fixture
def product_mix_ir(product_mix: BenchmarkProblem) -> dict[str, Any]:
    return copy.deepcopy(product_mix.ir)


def analyzed(ir: dict[str, Any]) -> AnalyzedModel:
    report, model = analyze_ir(ir)
    assert model is not None, [i.message for i in report.issues]
    return model


def all_problems() -> list[BenchmarkProblem]:
    return list(load_problems())


def ready_ir(problem: BenchmarkProblem) -> dict[str, Any]:
    """The gold IR with any numbers its prompt leaves out filled in from the benchmark."""
    if not problem.expected.needs_input:
        return problem.ir
    report, _ = analyze_ir(problem.ir)
    needed = [(n.param, n.key) for n in report.needs_input]
    return with_inputs(problem.ir, needed, problem.expected.inputs)


def minimal_ir(**overrides: Any) -> dict[str, Any]:
    """A tiny valid model that tests can break in one specific way."""
    ir: dict[str, Any] = {
        "name": "Tiny",
        "sets": [],
        "parameters": [{"name": "cap", "label": "Capacity", "unit": "units", "value": 10}],
        "variables": [
            {"name": "x", "label": "X", "unit": "units"},
            {"name": "y", "label": "Y", "unit": "units"},
        ],
        "objective": {"sense": "maximize", "name": "Value", "expression": "3*x + 2*y"},
        "constraints": [
            {"id": "cap_limit", "name": "Capacity", "lhs": "x + y", "sense": "<=", "rhs": "cap"}
        ],
    }
    ir.update(overrides)
    return ir


def indexed_ir() -> dict[str, Any]:
    """A 2x2 transportation model used by several tests."""
    return {
        "name": "Mini transport",
        "sets": [
            {"name": "Plants", "label": "Plants", "elements": ["Seattle", "San Diego"]},
            {"name": "Markets", "label": "Markets", "elements": ["New York", "Chicago"]},
        ],
        "parameters": [
            {
                "name": "supply",
                "label": "Supply",
                "unit": "cases",
                "index_sets": ["Plants"],
                "entries": [
                    {"key": ["Seattle"], "value": 350},
                    {"key": ["San Diego"], "value": 600},
                ],
            },
            {
                "name": "demand",
                "label": "Demand",
                "unit": "cases",
                "index_sets": ["Markets"],
                "entries": [
                    {"key": ["New York"], "value": 325},
                    {"key": ["Chicago"], "value": 300},
                ],
            },
            {
                "name": "cost",
                "label": "Cost per case",
                "unit": "$/case",
                "index_sets": ["Plants", "Markets"],
                "entries": [
                    {"key": ["Seattle", "New York"], "value": 2.5},
                    {"key": ["Seattle", "Chicago"], "value": 1.7},
                    {"key": ["San Diego", "New York"], "value": 2.5},
                    {"key": ["San Diego", "Chicago"], "value": 1.8},
                ],
            },
        ],
        "variables": [
            {
                "name": "ship",
                "label": "Cases shipped",
                "unit": "cases",
                "index_sets": ["Plants", "Markets"],
            }
        ],
        "objective": {
            "sense": "minimize",
            "name": "Shipping cost",
            "unit": "$",
            "expression": "sum(i in Plants, j in Markets: cost[i,j] * ship[i,j])",
        },
        "constraints": [
            {
                "id": "supply_limit",
                "name": "Supply",
                "forall": "i in Plants",
                "lhs": "sum(j in Markets: ship[i,j])",
                "sense": "<=",
                "rhs": "supply[i]",
            },
            {
                "id": "demand_met",
                "name": "Demand",
                "forall": "j in Markets",
                "lhs": "sum(i in Plants: ship[i,j])",
                "sense": ">=",
                "rhs": "demand[j]",
            },
        ],
    }
