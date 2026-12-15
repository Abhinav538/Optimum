"""The reference problem from the project brief, end to end (no API calls)."""

from __future__ import annotations

from typing import Any

import pyomo.environ as pyo
from pyomo.repn.standard_repn import generate_standard_repn

from app.ir.latex import render_latex
from app.ir.pyomo_builder import build_pyomo_model
from app.ir.validate import analyze_ir
from app.solvers import highs_pyomo
from app.solvers.base import SolveOptions, SolveStatus
from tests.conftest import analyzed, indexed_ir


def test_reference_formulation_is_valid(product_mix: Any) -> None:
    report, model = analyze_ir(product_mix.ir, source_text=product_mix.prompt)
    assert report.ok and model is not None
    assert [i.code for i in report.issues if i.severity != "info"] == []
    assert report.stats is not None
    assert (report.stats.variables, report.stats.constraints, report.stats.problem_class) == (
        2,
        2,
        "IP",
    )


def test_reference_latex_matches_expected_formulation(product_mix_ir: dict[str, Any]) -> None:
    latex = render_latex(analyzed(product_mix_ir))
    rows = {(r.kind, r.id): r.math for r in latex.rows}
    assert rows[("objective", None)] == r"\max\ Z = 40x + 30y"
    assert rows[("constraint", "capacity")] == r"x + y \le 100"
    assert rows[("constraint", "labor")] == r"2x + y \le 160"
    assert rows[("domain", None)] == r"x,\ y \in \mathbb{Z}_{\ge 0}"
    assert r"\begin{aligned}" in latex.document and r"\text{Available labor}" in latex.document


def test_reference_solves_to_known_optimum(product_mix_ir: dict[str, Any]) -> None:
    model = analyzed(product_mix_ir)
    result = highs_pyomo.solve(model, SolveOptions(solver="highs"))
    assert result.status is SolveStatus.OPTIMAL
    assert result.objective == 3600
    values = {v.label: result.values[v.index] for v in model.compiled.variables}  # type: ignore[index]
    assert values == {"x": 60, "y": 40}
    assert result.mip_gap is not None and result.mip_gap < 1e-6


def test_pyomo_model_matches_compiled_rows() -> None:
    """The Pyomo model and the compiled sparse model come from one evaluator; check they agree."""
    for ir in (indexed_ir(),):
        model = analyzed(ir)
        build = build_pyomo_model(model)
        var_index = {id(v): k for k, v in enumerate(build.var_data)}
        for row, con in zip(model.compiled.rows, build.con_data, strict=True):
            repn = generate_standard_repn(con.body)
            coefs = {
                var_index[id(v)]: c
                for v, c in zip(repn.linear_vars, repn.linear_coefs, strict=True)
            }
            assert coefs == row.coefs
            bound = con.upper if row.sense == "<=" else con.lower
            assert pyo.value(bound) - repn.constant == row.rhs


def test_indexed_transport_solves() -> None:
    model = analyzed(indexed_ir())
    result = highs_pyomo.solve(model, SolveOptions())
    assert result.status is SolveStatus.OPTIMAL
    # Chicago (300) is cheapest from Seattle (1.7); New York costs 2.5 from either plant.
    assert result.objective == 300 * 1.7 + 325 * 2.5
