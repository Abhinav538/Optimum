from __future__ import annotations

import json
import re
from typing import Any

import pytest

from app.ir import units
from app.ir.schema import is_identifier
from app.ir.semantics import is_reserved
from app.ir.validate import Limits, analyze_ir
from app.pipeline import solve_model
from tests.conftest import indexed_ir, minimal_ir


def codes(ir: dict[str, Any], **kw: Any) -> dict[str, str]:
    report, _ = analyze_ir(ir, **kw)
    return {i.code: i.severity for i in report.issues}


def issue(ir: dict[str, Any], code: str) -> Any:
    report, _ = analyze_ir(ir)
    return next(i for i in report.issues if i.code == code)


def test_minimal_model_is_clean() -> None:
    report, model = analyze_ir(minimal_ir())
    assert report.ok and model is not None
    assert [i for i in report.issues if i.severity != "info"] == []
    assert report.stats is not None and report.stats.problem_class == "LP"


def test_indexed_model_compiles() -> None:
    report, model = analyze_ir(indexed_ir())
    assert report.ok and model is not None
    assert len(model.compiled.variables) == 4
    assert [r.label for r in model.compiled.rows] == [
        "supply_limit[Seattle]",
        "supply_limit[San Diego]",
        "demand_met[New York]",
        "demand_met[Chicago]",
    ]
    seattle = model.compiled.rows[0]
    assert seattle.rhs == 350 and set(seattle.coefs.values()) == {1.0}


def test_schema_errors_have_json_pointer_paths() -> None:
    ir = minimal_ir()
    ir["constraints"][0]["sense"] = "<>"
    found = issue(ir, "SCHEMA")
    assert found.path == "/constraints/0/sense"


def test_sense_aliases_are_normalized() -> None:
    ir = minimal_ir()
    ir["constraints"][0]["sense"] = "≤"
    report, model = analyze_ir(ir)
    assert report.ok and model is not None
    assert model.ir.constraints[0].sense == "<="


def test_undefined_symbol_with_suggestion() -> None:
    ir = minimal_ir()
    ir["constraints"][0]["lhs"] = "x + yy"
    found = issue(ir, "UNDEFINED_SYMBOL")
    assert "Did you mean 'y'?" in found.message
    assert (found.start, found.end) == (4, 6)


def test_nonlinear_product_is_rejected_with_span() -> None:
    ir = minimal_ir()
    ir["constraints"][0]["lhs"] = "x*y + x"
    report, model = analyze_ir(ir)
    assert not report.ok and model is None
    found = next(i for i in report.issues if i.code == "NONLINEAR")
    assert found.path == "/constraints/0/lhs" and (found.start, found.end) == (0, 3)


def test_division_by_variable_is_nonlinear() -> None:
    ir = minimal_ir()
    ir["objective"]["expression"] = "x / y"
    assert codes(ir)["NONLINEAR"] == "error"


def test_parse_errors_are_reported() -> None:
    ir = minimal_ir()
    ir["constraints"][0]["lhs"] = "x ^ 2"
    found = issue(ir, "PARSE_ERROR")
    assert found.start == 2


def test_index_type_mismatch() -> None:
    ir = indexed_ir()
    ir["constraints"][0]["rhs"] = "demand[i]"
    found = issue(ir, "INDEX_TYPE_MISMATCH")
    assert "ranges over Plants" in found.message


def test_index_arity_and_unbound_index() -> None:
    ir = indexed_ir()
    ir["constraints"][0]["lhs"] = "sum(j in Markets: ship[j])"
    assert codes(ir)["INDEX_ARITY"] == "error"
    ir = indexed_ir()
    ir["constraints"][0]["lhs"] = "sum(j in Markets: ship[k,j])"
    assert codes(ir)["UNDEFINED_INDEX"] == "error"


def test_literal_elements_and_unknown_elements() -> None:
    ir = indexed_ir()
    ir["constraints"].append(
        {
            "id": "route_cap",
            "name": "Route cap",
            "lhs": "ship['Seattle', 'Chicago']",
            "sense": "<=",
            "rhs": "100",
        }
    )
    report, model = analyze_ir(ir)
    assert report.ok and model is not None
    ir["constraints"][-1]["lhs"] = "ship['Seattle', Boston]"
    assert codes(ir)["UNKNOWN_ELEMENT"] == "error"


def test_missing_parameter_values() -> None:
    ir = indexed_ir()
    ir["parameters"][2]["entries"].pop()
    found = issue(ir, "PARAM_MISSING_VALUE")
    assert "[San Diego, Chicago]" in found.message
    ir["parameters"][2]["default"] = 9.9
    report, _ = analyze_ir(ir)
    assert report.ok


def test_unused_and_unconstrained_variables() -> None:
    ir = minimal_ir()
    ir["variables"].append({"name": "z", "label": "Z"})
    assert codes(ir)["UNUSED_VARIABLE"] == "warning"
    ir = minimal_ir()
    ir["variables"].append({"name": "z", "label": "Z", "upper_bound": 5})
    ir["objective"]["expression"] = "3*x + 2*y + z"
    assert codes(ir)["UNCONSTRAINED_VARIABLE"] == "info"


def test_likely_unbounded_warning() -> None:
    ir = minimal_ir()
    ir["constraints"][0]["sense"] = ">="
    found = issue(ir, "LIKELY_UNBOUNDED")
    assert found.severity == "warning" and "Increasing x" in found.message


def test_unit_mismatch_warning() -> None:
    ir = minimal_ir()
    ir["parameters"] += [
        {"name": "hours_per_x", "label": "Hours per X", "unit": "hours/unit", "value": 2},
        {"name": "price_y", "label": "Price of Y", "unit": "$/unit", "value": 5},
    ]
    ir["constraints"][0]["lhs"] = "hours_per_x*x + price_y*y"
    found = issue(ir, "UNIT_MISMATCH")
    assert "time" in found.message and "money" in found.message


def test_units_are_quiet_when_consistent(product_mix_ir: dict[str, Any]) -> None:
    assert "UNIT_MISMATCH" not in codes(product_mix_ir)


@pytest.mark.parametrize(
    ("unit", "dimension"),
    [
        ("$/(case·thousand miles)", {"money": 1, "length": -1}),  # a grouped denominator
        ("$ per case per thousand miles", {"money": 1, "length": -1}),
        ("hours (overtime)", {"time": 1}),  # any other group is a note
        ("units of product A per hour", {"time": -1}),
        ("bikes/month", {"period": -1}),
        ("hours per week", {"time": 1, "period": -1}),
    ],
)
def test_unit_parsing(unit: str, dimension: dict[str, int]) -> None:
    assert units.parse_unit(unit) == dimension


@pytest.mark.parametrize(("cap_unit", "flagged"), [("units/month", False), ("units/hour", True)])
def test_a_rate_per_period_bounds_the_amount_in_one_period(cap_unit: str, flagged: bool) -> None:
    """'450 bikes per month' limits the bikes built in a month; 'units per hour' needs hours."""
    ir = minimal_ir()
    ir["parameters"][0]["unit"] = cap_unit
    assert ("UNIT_MISMATCH" in codes(ir)) is flagged


def test_duplicate_and_reserved_names() -> None:
    ir = minimal_ir()
    ir["variables"][1]["name"] = "x"
    assert codes(ir)["DUPLICATE_NAME"] == "error"
    ir = minimal_ir()
    ir["variables"][1]["name"] = "sum"  # part of the expression syntax
    assert codes(ir)["RESERVED_NAME"] == "error"


@pytest.mark.parametrize("name", ["__dict__", "__name__", "__proto__", "sum", "in"])
def test_dunder_names_and_expression_keywords_are_rejected(name: str) -> None:
    ir = minimal_ir()
    ir["variables"][0]["name"] = name
    ir["objective"]["expression"] = "2*y"
    ir["constraints"][0]["lhs"] = "y"
    report, model = analyze_ir(ir)
    assert model is None
    (issue,) = [i for i in report.issues if i.code == "RESERVED_NAME"]
    hint = re.search(r"for example '([^']+)'", issue.message)
    assert hint is not None, issue.message
    assert is_identifier(hint[1]) and not is_reserved(hint[1]), hint[1]


# Names Python or Pyomo use for something else: the IR allows them, and the Pyomo model renames
# its components where it must (a Pyomo model already has attributes 'name' and 'load').
EVERYDAY_NAMES = ["name", "load", "solve", "model", "m", "data", "value", "index", "type",
                  "return", "lambda", "open", "max", "_parent", "_data"]  # fmt: skip


@pytest.mark.parametrize("name", EVERYDAY_NAMES)
def test_names_python_or_pyomo_use_are_fine_as_variables(name: str) -> None:
    ir = minimal_ir()
    ir["variables"][0]["name"] = name
    ir["objective"]["expression"] = f"3*{name} + 2*y"
    ir["constraints"][0]["lhs"] = f"{name} + y"
    result = solve_model(ir)
    assert result.validation.ok, result.validation.issues
    assert result.solution is not None and result.solution.objective == 30
    assert result.solution.variables[0].label == name


def rename(ir: dict[str, Any], old: str, new: str) -> dict[str, Any]:
    """The model with every whole-word use of ``old`` (a name or an index) spelled ``new``."""
    text = re.sub(rf"(?<![A-Za-z0-9_]){old}(?![A-Za-z0-9_])", new, json.dumps(ir))
    renamed: dict[str, Any] = json.loads(text)
    return renamed


@pytest.mark.parametrize("name", EVERYDAY_NAMES)
def test_names_python_or_pyomo_use_are_fine_as_sets_parameters_and_indices(name: str) -> None:
    reference = solve_model(indexed_ir()).solution
    assert reference is not None
    for old in ("Plants", "supply", "i"):  # a set, a parameter, an index
        result = solve_model(rename(indexed_ir(), old, name))
        assert result.validation.ok, (old, result.validation.issues)
        assert result.solution is not None
        assert result.solution.objective == pytest.approx(reference.objective)


def test_private_looking_names_pyomo_does_not_use_are_fine() -> None:
    ir = minimal_ir()
    ir["parameters"][0]["name"] = "_cap"
    ir["constraints"][0]["rhs"] = "_cap"
    assert solve_model(ir).solution is not None


def test_a_dunder_index_name_is_rejected() -> None:
    ir = indexed_ir()
    ir["constraints"][0]["forall"] = "__i__ in Plants"
    ir["constraints"][0]["lhs"] = "sum(j in Markets: ship[__i__,j])"
    ir["constraints"][0]["rhs"] = "supply[__i__]"
    assert codes(ir)["NAME_CLASH"] == "error"


def test_constant_constraint() -> None:
    ir = minimal_ir()
    ir["constraints"][0]["lhs"] = "cap"
    ir["constraints"][0]["rhs"] = "5"
    assert codes(ir)["CONSTANT_CONSTRAINT"] == "error"


def test_size_limit() -> None:
    report, _ = analyze_ir(indexed_ir(), limits=Limits(max_variables=3))
    assert any(i.code == "SIZE_LIMIT" for i in report.issues) and not report.ok


def test_missing_info_must_reference_a_parameter() -> None:
    ir = minimal_ir(missing_info=[{"param": "nope", "question": "?"}])
    assert codes(ir)["MISSING_INFO_REF"] == "error"


def test_source_text_check(product_mix: Any) -> None:
    ir = dict(product_mix.ir)
    report, _ = analyze_ir(ir, source_text=product_mix.prompt)
    assert not [i for i in report.issues if i.code == "SOURCE_NOT_FOUND"]
    report, _ = analyze_ir(ir, source_text="something else entirely")
    assert any(i.code == "SOURCE_NOT_FOUND" for i in report.issues)


@pytest.mark.parametrize("bad", ["Plants", "t"])
def test_sets_and_indices_are_not_values(bad: str) -> None:
    ir = indexed_ir()
    ir["constraints"][0]["rhs"] = f"supply[i] + {bad}"
    report, _ = analyze_ir(ir)
    assert not report.ok


def test_lagged_index_drops_out_of_range_terms() -> None:
    ir: dict[str, Any] = {
        "name": "Inventory",
        "sets": [{"name": "T", "label": "Periods", "elements": ["1", "2", "3"]}],
        "parameters": [
            {
                "name": "d",
                "label": "Demand",
                "index_sets": ["T"],
                "entries": [
                    {"key": ["1"], "value": 5},
                    {"key": ["2"], "value": 7},
                    {"key": ["3"], "value": 4},
                ],
            },
        ],
        "variables": [
            {"name": "make", "label": "Production", "index_sets": ["T"]},
            {"name": "inv", "label": "Inventory", "index_sets": ["T"]},
        ],
        "objective": {
            "sense": "minimize",
            "name": "Cost",
            "expression": "sum(t in T: 2*make[t] + inv[t])",
        },
        "constraints": [
            {
                "id": "balance",
                "name": "Balance",
                "forall": "t in T",
                "lhs": "inv[t-1] + make[t] - inv[t]",
                "sense": "==",
                "rhs": "d[t]",
            },
        ],
    }
    report, model = analyze_ir(ir)
    assert report.ok and model is not None
    first, second = model.compiled.rows[0], model.compiled.rows[1]
    lookup = model.compiled.var_lookup
    assert (
        lookup[("inv", ("1",))] not in second.coefs or second.coefs[lookup[("inv", ("1",))]] == 1.0
    )
    assert len(first.coefs) == 2  # inv[0] does not exist, so only make[1] - inv[1]
    assert len(second.coefs) == 3


def test_missing_indexed_entry_flagged_by_missing_info_becomes_a_question() -> None:
    ir = indexed_ir()
    demand = ir["parameters"][1]
    demand["entries"] = [e for e in demand["entries"] if e["key"] != ["Chicago"]]
    ir["missing_info"] = [
        {"param": "demand", "key": ["Chicago"], "question": "How many cases does Chicago need?"}
    ]
    report, model = analyze_ir(ir)
    assert model is None and not report.blocking_errors
    [needed] = report.needs_input
    assert needed.label == "Demand (Chicago)" and needed.key == ["Chicago"] and needed.flagged
    assert [i.code for i in report.errors] == ["NEEDS_INPUT"]
    # Unflagged gaps stay real errors (the formulation should have asked), with a question too.
    ir["missing_info"] = []
    report, _ = analyze_ir(ir)
    assert [i.code for i in report.blocking_errors] == ["PARAM_MISSING_VALUE"]
    assert report.needs_input[0].question == "What is the demand (Chicago) (in cases)?"


def test_entered_values_are_marked_as_user_provided() -> None:
    ir = minimal_ir(missing_info=[{"param": "cap", "question": "Capacity?"}])
    assert codes(ir)["USER_PROVIDED"] == "info"


def test_expansion_budget_stops_huge_sums() -> None:
    from app.ir.compiler import LinAlgebra
    from app.ir.semantics import EvaluationError, Evaluator

    _, model = analyze_ir(indexed_ir())
    assert model is not None
    evaluator = Evaluator(model.symbols, LinAlgebra({}), budget=3)  # iterating never builds terms
    list(evaluator.iter_env(model.constraints[0].bindings, {}))  # 2 terms: within budget
    with pytest.raises(EvaluationError, match="more than 3 terms"):
        list(evaluator.iter_env(model.constraints[1].bindings, {}))  # 2 more: over


def test_parameter_key_count_is_capped() -> None:
    from app.ir.semantics import MAX_PARAM_KEYS

    big = [str(i) for i in range(2000)]
    ir = indexed_ir()
    ir["sets"] += [
        {"name": "A", "label": "A", "elements": big},
        {"name": "B", "label": "B", "elements": big},
    ]
    ir["parameters"].append(
        {"name": "huge", "label": "Huge", "index_sets": ["A", "B"], "entries": []}
    )
    report, _ = analyze_ir(ir)
    assert any(i.code == "SIZE_LIMIT" and f"{MAX_PARAM_KEYS:,}" in i.message for i in report.issues)


@pytest.mark.parametrize(
    "cid", ["name", "solve", "objective", "cap", "x", "max", "_parent", "__dict__"]
)
def test_constraint_ids_may_repeat_reserved_or_symbol_names(cid: str) -> None:
    """Only the Pyomo component is renamed; the constraint keeps its id everywhere else."""
    ir = minimal_ir()
    ir["constraints"][0]["id"] = cid
    result = solve_model(ir)
    assert result.solution is not None
    assert result.solution.objective == 30
    assert [c.id for c in result.solution.constraints] == [cid]
