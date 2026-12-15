from __future__ import annotations

from typing import Any

import pytest

from app.analysis.geometry import Viewport, region_2d
from app.analysis.tunables import apply_overrides, find_tunables, slider_range
from app.benchmarks.registry import get_problem
from app.ir.schema import ModelIR
from app.pipeline import solve_model
from tests.conftest import analyzed, indexed_ir, minimal_ir


def _rounded(points: list[tuple[float, float]]) -> set[tuple[float, float]]:
    return {(round(x, 6) + 0.0, round(y, 6) + 0.0) for x, y in points}


def test_reference_feasible_region(product_mix_ir: dict[str, Any]) -> None:
    model = analyzed(product_mix_ir)
    region = region_2d(model.compiled, 0, 1, [60.0, 40.0])
    assert region.region == "bounded"
    assert _rounded(region.polygon) == {(0, 0), (80, 0), (60, 40), (0, 100)}
    vertex = {(v.x, v.y): v for v in region.vertices}
    assert vertex[(60.0, 40.0)].objective == 3600
    assert set(vertex[(60.0, 40.0)].lines) == {"Production capacity", "Available labor"}
    assert vertex[(80.0, 0.0)].objective == 3200
    assert region.objective.value == 3600
    assert all(line.binding for line in region.lines)
    # Both lines are fully visible: capacity hits (100, 0) and labor hits (0, 160).
    assert region.viewport.xmax >= 100
    assert region.viewport.ymax >= 160
    assert region.lattice is not None
    assert (60.0, 40.0) in region.lattice.points or region.lattice.step > 1


def test_unbounded_and_empty_regions() -> None:
    model = analyzed(
        minimal_ir(
            constraints=[
                {"id": "floor", "name": "Floor", "lhs": "x + y", "sense": ">=", "rhs": "2"}
            ]
        )
    )
    assert region_2d(model.compiled, 0, 1, None).region == "unbounded"
    model = analyzed(
        minimal_ir(
            constraints=[
                {"id": "a", "name": "A", "lhs": "x + y", "sense": "<=", "rhs": "1"},
                {"id": "b", "name": "B", "lhs": "x", "sense": ">=", "rhs": "3"},
            ]
        )
    )
    region = region_2d(model.compiled, 0, 1, None)
    assert region.region == "empty"
    assert region.polygon == []


def test_empty_region_is_framed_around_the_conflict() -> None:
    """Infeasible contracts: 2x + 5y <= 160 cannot reach the corner x >= 30, y >= 25."""
    model = analyzed(
        minimal_ir(
            constraints=[
                {"id": "hours", "name": "Hours", "lhs": "2*x + 5*y", "sense": "<=", "rhs": "160"},
                {"id": "chairs", "name": "Chairs", "lhs": "x", "sense": ">=", "rhs": "30"},
                {"id": "tables", "name": "Tables", "lhs": "y", "sense": ">=", "rhs": "25"},
            ]
        )
    )
    region = region_2d(model.compiled, 0, 1, None)
    assert region.region == "empty"
    vp = region.viewport
    # Both intercepts of the hours line and the contracts' corner (30, 25) are in view.
    assert vp.xmax >= 80 and vp.ymax >= 32
    assert all(line.segment is not None for line in region.lines)


def test_a_single_feasible_point_is_not_empty() -> None:
    model = analyzed(
        minimal_ir(
            constraints=[
                {"id": "hours", "name": "Hours", "lhs": "2*x + 5*y", "sense": "<=", "rhs": "185"},
                {"id": "chairs", "name": "Chairs", "lhs": "x", "sense": ">=", "rhs": "30"},
                {"id": "tables", "name": "Tables", "lhs": "y", "sense": ">=", "rhs": "25"},
            ]
        )
    )
    region = region_2d(model.compiled, 0, 1, [30.0, 25.0])
    assert region.region == "bounded"
    assert _rounded(region.polygon) == {(30, 25)}
    assert region.optimum == (30, 25)


def test_slice_fixes_other_variables() -> None:
    model = analyzed(indexed_ir())
    values = [0.0, 300.0, 325.0, 0.0]  # ship[S,NY], ship[S,Chi], ship[SD,NY], ship[SD,Chi]
    region = region_2d(model.compiled, 0, 2, values)
    assert {f.label for f in region.fixed} == {"ship[Seattle, Chicago]", "ship[San Diego, Chicago]"}
    assert region.optimum == (0.0, 325.0)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (160, (0, 320, 1, True)),
        (0.25, (0, 0.5, 0.005, False)),
        (-40, (-80, 0, 1, True)),
        (0, (0, 10, 1, True)),
        (5000, (0, 10000, 50, True)),
    ],
)
def test_slider_ranges(value: float, expected: tuple[float, float, float, bool]) -> None:
    lo, hi, step, integer = slider_range(value)
    assert (lo, hi, integer) == (expected[0], expected[1], expected[3])
    assert step == pytest.approx(expected[2])


def test_reference_tunables(product_mix_ir: dict[str, Any]) -> None:
    tunables = {t.id: t for t in find_tunables(analyzed(product_mix_ir))}
    assert tunables["param:max_units"].label == "Production capacity"
    assert tunables["param:max_units"].unit == "units"
    assert tunables["param:labor_hours"].label == "Available labor"
    assert tunables["param:labor_hours"].value == 160
    assert tunables["param:labor_hours"].constraint_ids == ["labor"]
    assert tunables["param:profit_a"].kind == "objective"
    assert len(tunables) == 4


def test_literal_tunables_and_overrides() -> None:
    ir = minimal_ir()
    ir["constraints"][0]["rhs"] = "100"
    ir["objective"]["expression"] = "40*x + 30*y"
    model = analyzed(ir)
    tunables = find_tunables(model)
    ids = {t.label: t.id for t in tunables}
    assert set(ids) == {"Capacity", "Objective coefficient of X", "Objective coefficient of Y"}
    new_ir, ignored = apply_overrides(
        model.ir,
        tunables,
        {ids["Capacity"]: 120, ids["Objective coefficient of X"]: 45.5, "bogus": 1},
    )
    assert ignored == ["bogus"]
    assert new_ir.constraints[0].rhs == "120"
    assert new_ir.objective.expression == "45.5*x + 30*y"


def test_indexed_param_tunables() -> None:
    tunables = {t.id: t for t in find_tunables(analyzed(indexed_ir()))}
    assert "param:supply[Seattle]" in tunables
    assert "param:demand[Chicago]" in tunables
    assert "param:cost[San Diego,New York]" in tunables
    model = analyzed(indexed_ir())
    new_ir, _ = apply_overrides(model.ir, list(tunables.values()), {"param:supply[Seattle]": 10})
    assert isinstance(new_ir, ModelIR)
    supply = new_ir.param_by_name("supply")
    assert supply is not None
    assert supply.entries[0].value == 10


def test_override_resolves_new_optimum(product_mix_ir: dict[str, Any]) -> None:
    result = solve_model(product_mix_ir, overrides={"param:labor_hours": 180})
    assert result.solution is not None
    assert result.solution.objective == 3800
    assert [v.value for v in result.solution.variables] == [80, 20]
    assert result.ir is not None
    assert result.ir["parameters"][5]["value"] == 180


def test_tunables_keep_base_ranges_under_overrides(product_mix_ir: dict[str, Any]) -> None:
    result = solve_model(product_mix_ir, overrides={"param:labor_hours": 300})
    labor = next(t for t in result.tunables if t.id == "param:labor_hours")
    # The slider must not rescale while it is being dragged: range comes from the base model.
    assert (labor.value, labor.original, labor.min, labor.max) == (300, 160, 0, 320)
    capacity = next(t for t in result.tunables if t.id == "param:max_units")
    assert capacity.value == capacity.original == 100


def test_pinned_viewport_is_kept_and_grows_only_when_needed(
    product_mix_ir: dict[str, Any],
) -> None:
    model = analyzed(product_mix_ir)
    auto = region_2d(model.compiled, 0, 1, [60.0, 40.0]).viewport
    pin = Viewport(xmin=0, xmax=150, ymin=0, ymax=200)
    kept = region_2d(model.compiled, 0, 1, [60.0, 40.0], pin)
    assert kept.viewport == pin
    assert kept.viewport != auto

    # Optimum (and region corners) outside the pinned window: the window grows to show them.
    small = Viewport(xmin=0, xmax=50, ymin=0, ymax=50)
    grown = region_2d(model.compiled, 0, 1, [60.0, 40.0], small).viewport
    assert grown.xmax >= 100 and grown.ymax >= 100
    assert (grown.xmin, grown.ymin) == (0, 0)

    # A degenerate pin is ignored in favour of the automatic fit.
    bad = Viewport(xmin=10, xmax=10, ymin=0, ymax=5)
    assert region_2d(model.compiled, 0, 1, [60.0, 40.0], bad).viewport == auto


def test_solve_model_passes_pinned_viewport(product_mix_ir: dict[str, Any]) -> None:
    pin = Viewport(xmin=0, xmax=200, ymin=0, ymax=250)
    result = solve_model(product_mix_ir, overrides={"param:max_units": 90}, plot_viewport=pin)
    assert result.plot is not None and result.plot.region is not None
    assert result.plot.region.viewport == pin


def test_utilization_reads_each_row_the_way_round_people_write_it() -> None:
    """Shipped ≤ capacity·open is 7,000 of 9,000 used, not −2,000 ≤ 0 as the solver sees it."""
    result = solve_model(get_problem("facility_location").ir)
    assert result.plot is not None
    rows = {(u.constraint_id, tuple(u.key)): u for u in result.plot.utilization}
    columbus = rows[("open_capacity", ("Columbus",))]
    assert (columbus.activity, columbus.rhs) == (-2000, 0)
    assert (columbus.left, columbus.right) == (7000, 9000)
    assert columbus.ratio == pytest.approx(7000 / 9000)
    assert not columbus.binding
    dallas = rows[("open_capacity", ("Dallas",))]  # closed: nothing shipped, nothing available
    assert (dallas.left, dallas.right, dallas.ratio, dallas.binding) == (0, 0, None, True)
    for u in result.plot.utilization:
        assert u.left - u.right == pytest.approx(u.activity - u.rhs, abs=1e-6)

    balance = solve_model(get_problem("production_planning").ir).plot
    assert balance is not None
    january = next(u for u in balance.utilization if u.key == ["January"] and u.sense == "==")
    assert (january.activity, january.rhs) == (-300, -300)
    assert january.left == january.right == 450  # 450 built = 150 kept + 300 sold
