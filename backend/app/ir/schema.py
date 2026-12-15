"""The Optimum intermediate representation (IR).

The IR is the contract between the language model and everything deterministic
downstream. It is plain, strictly typed JSON: the model is *described*, never
*executed*. Expressions (objective, constraint sides) are strings in a tiny
linear-expression language (see ``app.ir.expr``) that is parsed by a
hand-written parser -- nothing in the IR is ever passed to ``eval``/``exec``.

Example (the reference product-mix problem)::

    {
      "name": "Factory product mix",
      "variables": [{"name": "x", "label": "Product A", "domain": "integer", ...}],
      "objective": {"sense": "maximize", "name": "Profit", "expression": "40*x + 30*y"},
      "constraints": [
        {"id": "labor", "name": "Available labor", "lhs": "2*x + y", "sense": "<=",
         "rhs": "labor_hours", ...}
      ]
    }
"""

from __future__ import annotations

import re
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

IR_VERSION: Literal["1.0"] = "1.0"

IDENTIFIER_PATTERN = r"^[A-Za-z_][A-Za-z0-9_]*$"
_IDENTIFIER_RE = re.compile(IDENTIFIER_PATTERN)

Identifier = Annotated[
    str,
    Field(
        pattern=IDENTIFIER_PATTERN,
        max_length=48,
        description="Identifier: letters, digits and underscores; must not start with a digit.",
    ),
]

Sense = Literal["<=", ">=", "=="]
Domain = Literal["continuous", "integer", "binary"]
ObjectiveSense = Literal["maximize", "minimize"]

_SENSE_ALIASES = {
    "<=": "<=",
    "=<": "<=",
    "≤": "<=",
    "<": "<=",
    ">=": ">=",
    "=>": ">=",
    "≥": ">=",
    ">": ">=",
    "==": "==",
    "=": "==",
}
_OBJECTIVE_ALIASES = {
    "max": "maximize",
    "maximise": "maximize",
    "min": "minimize",
    "minimise": "minimize",
}


def is_identifier(text: str) -> bool:
    return bool(_IDENTIFIER_RE.match(text))


class _IRBase(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class SetDef(_IRBase):
    """A finite, ordered index set, e.g. Plants = [Seattle, San Diego]."""

    name: Identifier = Field(
        description="Set name used in index_sets and sum/forall bindings, e.g. 'Plants'."
    )
    label: str = Field(description="Human-readable label, e.g. 'Factories'.")
    elements: list[str] = Field(
        description="Ordered element names. Order matters for lagged references like inv[t-1]."
    )

    @field_validator("elements", mode="before")
    @classmethod
    def _stringify_elements(cls, value: Any) -> Any:
        if isinstance(value, list):
            return [str(v) if isinstance(v, int | float) else v for v in value]
        return value


class ParamEntry(_IRBase):
    """One value of an indexed parameter, e.g. cost[Seattle, Chicago] = 1.7."""

    key: list[str] = Field(description="One element per index set of the parameter, in order.")
    value: float

    @field_validator("key", mode="before")
    @classmethod
    def _stringify_key(cls, value: Any) -> Any:
        if isinstance(value, list):
            return [str(v) if isinstance(v, int | float) else v for v in value]
        return value


class Parameter(_IRBase):
    """Known data. Scalar parameters use ``value``; indexed ones use ``entries``."""

    name: Identifier
    label: str = Field(description="Human-readable meaning, e.g. 'Available labor'.")
    unit: str | None = Field(
        default=None, description="Unit of the value, e.g. 'hours' or '$/unit'."
    )
    index_sets: list[Identifier] = Field(
        default_factory=list,
        description="Names of the sets indexing this parameter; empty for a scalar.",
    )
    value: float | None = Field(
        default=None,
        description="Value of a scalar parameter. null for an indexed parameter, or when the "
        "description does not give the number (then list it in missing_info).",
    )
    entries: list[ParamEntry] = Field(
        default_factory=list, description="Values of an indexed parameter (empty for a scalar)."
    )
    default: float | None = Field(
        default=None,
        description="Indexed parameters only: value used for keys missing from entries (null = all keys required).",
    )
    source_text: str | None = Field(
        default=None,
        description="Shortest exact phrase of the description that states this value, copied "
        "character for character; null if the description does not state it.",
    )


class Variable(_IRBase):
    """A decision variable, possibly indexed (one instance per key)."""

    name: Identifier
    label: str = Field(
        description="Short human-readable name, e.g. 'Product A' or 'Units shipped'."
    )
    unit: str | None = None
    index_sets: list[Identifier] = Field(default_factory=list)
    domain: Domain = "continuous"
    lower_bound: float | None = Field(default=0.0, description="null means unbounded below.")
    upper_bound: float | None = Field(default=None, description="null means unbounded above.")

    @field_validator("domain", mode="before")
    @classmethod
    def _normalize_domain(cls, value: Any) -> Any:
        if isinstance(value, str):
            lowered = value.strip().lower()
            return {
                "real": "continuous",
                "int": "integer",
                "bool": "binary",
                "boolean": "binary",
            }.get(lowered, lowered)
        return value


class Objective(_IRBase):
    sense: ObjectiveSense
    name: str = Field(description="What is optimized, e.g. 'Total profit'.")
    unit: str | None = None
    expression: str = Field(description="Linear expression, e.g. '40*x + 30*y'.")

    @field_validator("sense", mode="before")
    @classmethod
    def _normalize_sense(cls, value: Any) -> Any:
        if isinstance(value, str):
            lowered = value.strip().lower()
            return _OBJECTIVE_ALIASES.get(lowered, lowered)
        return value

    @field_validator("expression", mode="before")
    @classmethod
    def _stringify(cls, value: Any) -> Any:
        return _number_to_str(value)


class Constraint(_IRBase):
    """lhs sense rhs, repeated for every key of forall when forall is given."""

    id: Identifier = Field(description="Stable snake_case id, e.g. 'labor'.")
    name: str = Field(description="Human-readable name, e.g. 'Available labor'.")
    forall: str | None = Field(
        default=None,
        description="Optional index bindings, e.g. 'i in Plants' or 'i in Plants, t in Periods'.",
    )
    lhs: str = Field(description="Linear expression, e.g. 'sum(j in Markets: ship[i,j])'.")
    sense: Sense
    rhs: str = Field(
        description="Linear expression, usually a number or parameter, e.g. 'supply[i]'."
    )
    explanation: str = Field(
        default="", description="One plain-English sentence explaining the constraint."
    )
    source_text: str | None = Field(
        default=None,
        description="Exact phrase in the user's description this constraint came from.",
    )

    @field_validator("sense", mode="before")
    @classmethod
    def _normalize_sense(cls, value: Any) -> Any:
        if isinstance(value, str):
            return _SENSE_ALIASES.get(value.strip(), value)
        return value

    @field_validator("lhs", "rhs", mode="before")
    @classmethod
    def _stringify(cls, value: Any) -> Any:
        return _number_to_str(value)

    @field_validator("forall", mode="before")
    @classmethod
    def _empty_forall(cls, value: Any) -> Any:
        if isinstance(value, str) and not value.strip():
            return None
        return value


class MissingInfo(_IRBase):
    """A number the description does not give. The parameter's value stays null until the user
    enters it; the model is never solved with a made-up value."""

    param: Identifier = Field(description="The parameter whose value is missing (it stays null).")
    key: list[str] = Field(default_factory=list, description="Entry key for indexed parameters.")
    question: str = Field(
        description="What the user still needs to tell us, phrased as a question."
    )


class ModelIR(_IRBase):
    """A complete linear / mixed-integer optimization model."""

    ir_version: Literal["1.0"] = IR_VERSION
    name: str = Field(description="Short title, e.g. 'Factory product mix'.")
    summary: str = Field(
        default="", description="One-sentence description of the decision problem."
    )
    sets: list[SetDef] = Field(default_factory=list)
    parameters: list[Parameter] = Field(default_factory=list)
    variables: list[Variable]
    objective: Objective
    constraints: list[Constraint] = Field(default_factory=list)
    assumptions: list[str] = Field(
        default_factory=list,
        description="Anything assumed that the description did not state explicitly.",
    )
    missing_info: list[MissingInfo] = Field(
        default_factory=list,
        description="Numbers the model needs that the description does not give. Their parameter "
        "values stay null; the user is asked for them before solving.",
    )

    # -- lookups ---------------------------------------------------------
    def set_by_name(self, name: str) -> SetDef | None:
        return next((s for s in self.sets if s.name == name), None)

    def param_by_name(self, name: str) -> Parameter | None:
        return next((p for p in self.parameters if p.name == name), None)

    def var_by_name(self, name: str) -> Variable | None:
        return next((v for v in self.variables if v.name == name), None)

    def constraint_by_id(self, cid: str) -> Constraint | None:
        return next((c for c in self.constraints if c.id == cid), None)


def _number_to_str(value: Any) -> Any:
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return repr(value) if not value.is_integer() else str(int(value))
    return value


def ir_json_schema() -> dict[str, Any]:
    """JSON Schema of the IR, served at GET /api/schema/ir for tools that write models."""
    schema = ModelIR.model_json_schema()
    schema["title"] = "Optimum model IR"
    return schema
