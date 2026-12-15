"""The format Claude answers in when it formulates a model, and its conversion to the IR.

Claude's response is constrained to :func:`formulation_schema` (structured outputs), so it
is always parseable JSON with the right shape. :func:`to_ir` turns the model in it into
the IR, and everything else (names resolve, expressions are linear, numbers are grounded
in the description) is checked deterministically by :func:`app.ir.validate.analyze_ir`.

The answer format is the IR with a few changes, all for the grammar the API compiles from
the schema to constrain the output. That grammar grows with every optional property and
with every union, such as a nullable field, and the API rejects it when it is too large:
it rejected the IR's own schema, with ten nullable fields, while this one compiles.

* Every property is required: an explicit value is also clearer than an omitted key.
* Only two properties can be null: ``model`` (for ``cannot_formulate``) and a parameter's
  ``value`` (a number the description does not give, which the user is then asked for).
  Text that may be absent (units, ``forall``, ``source_text``) is ``""`` instead.
* A variable's bounds are one boolean, ``nonnegative``. Any other limit on a variable is a
  constraint, which also gives it an explanation and a slider.
* Indexed parameters list every key; there is no ``default`` for keys left out.
* Keywords the API does not support (``maxLength``, ``default``) are dropped, and
  ``ir_version`` is left out: :func:`to_ir` fills it in.
"""

from __future__ import annotations

import json
from functools import lru_cache
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.ir.schema import (
    IR_VERSION,
    Domain,
    Identifier,
    MissingInfo,
    ObjectiveSense,
    ParamEntry,
    Sense,
    SetDef,
)

FormulationKind = Literal["model", "cannot_formulate"]

# Keywords removed from the generated schema. ``properties`` and ``$defs`` are mappings of
# names, so a field that happens to be called "default" or "title" is never removed.
_DROPPED_KEYWORDS = frozenset({"default", "title", "maxLength", "minLength", "examples"})
_NAME_MAPPINGS = frozenset({"properties", "$defs"})


class _Answer(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Parameter(_Answer):
    """Known data. A scalar parameter has a value; an indexed one lists every key in entries."""

    name: Identifier
    label: str = Field(description="Human-readable meaning, e.g. 'Available labor'.")
    unit: str = Field(description="Unit of the value, e.g. 'hours' or '$/unit'; '' if none.")
    index_sets: list[Identifier] = Field(
        description="Names of the sets indexing this parameter; empty for a scalar."
    )
    value: float | None = Field(
        description="Scalar: the number, or null when the description does not give it (then "
        "list it in missing_info). Indexed: null."
    )
    entries: list[ParamEntry] = Field(
        description="Indexed: one entry per key; a key whose number the description does not "
        "give is left out and listed in missing_info. Scalar: empty."
    )
    source_text: str = Field(
        description="Shortest exact phrase of the description that states this value, copied "
        "character for character; '' if the description does not state it."
    )


class Variable(_Answer):
    """A decision variable, possibly indexed (one instance per key)."""

    name: Identifier
    label: str = Field(
        description="Short human-readable name, e.g. 'Product A' or 'Units shipped'."
    )
    unit: str = Field(description="Unit, e.g. 'units' or 'kg'; '' if none.")
    index_sets: list[Identifier]
    domain: Domain
    nonnegative: bool = Field(
        description="true for a decision that cannot be negative (almost every decision); "
        "false for one that can go either way, such as a net change."
    )


class Objective(_Answer):
    sense: ObjectiveSense
    name: str = Field(description="What is optimized, e.g. 'Total profit'.")
    unit: str = Field(description="Unit of the objective, e.g. '$'; '' if none.")
    expression: str = Field(description="Linear expression, e.g. '40*x + 30*y'.")


class Constraint(_Answer):
    """lhs sense rhs, repeated for every key of forall unless forall is ''."""

    id: Identifier = Field(description="Stable snake_case id, e.g. 'labor'.")
    name: str = Field(description="Human-readable name, e.g. 'Available labor'.")
    forall: str = Field(
        description="Index bindings, e.g. 'i in Plants' or 'i in Plants, t in Periods'; '' for "
        "a single constraint."
    )
    lhs: str = Field(description="Linear expression, e.g. 'sum(j in Markets: ship[i,j])'.")
    sense: Sense
    rhs: str = Field(
        description="Linear expression, usually a number or parameter, e.g. 'supply[i]'."
    )
    explanation: str = Field(description="One plain-English sentence explaining the constraint.")
    source_text: str = Field(
        description="Exact phrase of the description this constraint comes from; '' if none."
    )


class Model(_Answer):
    """A complete linear / mixed-integer optimization model."""

    name: str = Field(description="Short title, e.g. 'Factory product mix'.")
    summary: str = Field(description="One-sentence description of the decision problem.")
    sets: list[SetDef]
    parameters: list[Parameter]
    variables: list[Variable]
    objective: Objective
    constraints: list[Constraint]
    assumptions: list[str] = Field(
        description="Anything assumed that the description did not state explicitly."
    )
    missing_info: list[MissingInfo] = Field(
        description="Numbers the model needs that the description does not give. Their "
        "parameter values stay null; the user is asked for them before solving."
    )


class FormulationOutput(_Answer):
    """What Claude returns for one description."""

    kind: FormulationKind = Field(
        description="'model' for a decision problem a linear or mixed-integer model can express; "
        "'cannot_formulate' otherwise."
    )
    message: str = Field(
        description="Empty for a model. For cannot_formulate: one or two sentences telling the "
        "user why, and what to describe instead."
    )
    model: Model | None = Field(description="The model, or null for cannot_formulate.")


def _strict(node: Any) -> Any:
    if isinstance(node, list):
        return [_strict(item) for item in node]
    if not isinstance(node, dict):
        return node
    out: dict[str, Any] = {}
    for key, value in node.items():
        if key in _DROPPED_KEYWORDS:
            continue
        if key in _NAME_MAPPINGS:
            out[key] = {name: _strict(sub) for name, sub in value.items()}
        else:
            out[key] = _strict(value)
    if out.get("type") == "object":
        out["required"] = list(out.get("properties", {}))
        out["additionalProperties"] = False
    return out


@lru_cache(maxsize=1)
def formulation_schema() -> dict[str, Any]:
    """The strict JSON Schema sent as ``output_config.format.schema``."""
    return _strict(FormulationOutput.model_json_schema())  # type: ignore[no-any-return]


def union_properties(schema: dict[str, Any]) -> list[str]:
    """Properties typed as a union (``anyOf``), as ``Definition.property`` or ``property``."""
    found = [
        f"{name}.{prop}"
        for name, definition in schema.get("$defs", {}).items()
        for prop, sub in definition.get("properties", {}).items()
        if "anyOf" in sub
    ]
    found += [prop for prop, sub in schema.get("properties", {}).items() if "anyOf" in sub]
    return sorted(found)


# Text fields that are "" in an answer when absent, and null in the IR.
_OPTIONAL_TEXT: dict[str, tuple[str, ...]] = {
    "parameters": ("unit", "source_text"),
    "variables": ("unit",),
    "constraints": ("forall", "source_text"),
}


def _items(value: Any) -> list[dict[str, Any]]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _absent_to_null(item: dict[str, Any], field: str) -> None:
    value = item.get(field)
    if isinstance(value, str) and not value.strip():
        item[field] = None


def to_ir(model: dict[str, Any]) -> dict[str, Any]:
    """The IR for a model in the answer format, as a new dict.

    It runs before validation, so anything unexpected is passed through unchanged for the
    validator to report (a ``nonnegative`` that is not a boolean, for instance, stays and is
    reported as an unknown field). A model already in IR form comes through unchanged.
    """
    ir: dict[str, Any] = {"ir_version": IR_VERSION, **json.loads(json.dumps(model))}
    for key, fields in _OPTIONAL_TEXT.items():
        for item in _items(ir.get(key)):
            for field in fields:
                _absent_to_null(item, field)
    if isinstance(objective := ir.get("objective"), dict):
        _absent_to_null(objective, "unit")
    for variable in _items(ir.get("variables")):
        if isinstance(variable.get("nonnegative"), bool):
            variable["lower_bound"] = 0.0 if variable.pop("nonnegative") else None
            variable["upper_bound"] = None
    return ir
