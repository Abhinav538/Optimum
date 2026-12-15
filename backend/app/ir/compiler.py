"""Instantiate an IR into a flat, sparse model (one row per constraint instance).

The compiled model is the canonical numeric form used by the OR-Tools backends,
the sensitivity / infeasibility analyses, the 2-D geometry and the sliders. It is
produced by the same evaluator that builds the Pyomo model, so both agree.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

from app.ir import expr as ast
from app.ir.schema import ModelIR
from app.ir.semantics import Env, EvaluationError, Evaluator, SymbolTable

COEF_EPS = 1e-12


class CompileError(ValueError):
    pass


@dataclass
class LinExpr:
    """sum(coefs[j] * x_j) + const"""

    coefs: dict[int, float] = field(default_factory=dict)
    const: float = 0.0

    @property
    def is_constant(self) -> bool:
        return not self.coefs

    def scaled(self, k: float) -> LinExpr:
        return LinExpr({j: c * k for j, c in self.coefs.items()}, self.const * k)


class LinAlgebra:
    def __init__(self, var_lookup: dict[tuple[str, tuple[str, ...]], int]) -> None:
        self.var_lookup = var_lookup

    def const(self, value: float) -> LinExpr:
        return LinExpr({}, value)

    def var(self, name: str, key: tuple[str, ...]) -> LinExpr:
        try:
            return LinExpr({self.var_lookup[(name, key)]: 1.0}, 0.0)
        except KeyError as exc:
            raise EvaluationError(
                f"{name}[{', '.join(key)}] is not a valid variable instance."
            ) from exc

    def add(self, a: LinExpr, b: LinExpr) -> LinExpr:
        coefs = dict(a.coefs)
        for j, c in b.coefs.items():
            coefs[j] = coefs.get(j, 0.0) + c
        return LinExpr(coefs, a.const + b.const)

    def sub(self, a: LinExpr, b: LinExpr) -> LinExpr:
        return self.add(a, b.scaled(-1.0))

    def neg(self, a: LinExpr) -> LinExpr:
        return a.scaled(-1.0)

    def mul(self, a: LinExpr, b: LinExpr) -> LinExpr:
        if a.is_constant:
            return b.scaled(a.const)
        if b.is_constant:
            return a.scaled(b.const)
        raise EvaluationError("Product of two variable expressions is not linear.")

    def div(self, a: LinExpr, b: LinExpr) -> LinExpr:
        if not b.is_constant:
            raise EvaluationError("Division by a variable expression is not linear.")
        if b.const == 0:
            raise EvaluationError("Division by zero.")
        return a.scaled(1.0 / b.const)

    def total(self, terms: list[LinExpr]) -> LinExpr:
        out = LinExpr()
        for t in terms:
            out = self.add(out, t)
        return out


@dataclass
class VarInstance:
    index: int
    name: str
    key: tuple[str, ...]
    label: str  # e.g. "ship[Seattle, Chicago]"
    title: str  # human label, e.g. "Units shipped (Seattle, Chicago)"
    domain: str
    lower: float | None
    upper: float | None
    unit: str | None

    @property
    def is_integer(self) -> bool:
        return self.domain in ("integer", "binary")


@dataclass
class RowInstance:
    index: int
    constraint_id: str
    key: tuple[str, ...]
    label: str  # e.g. "supply[Seattle]"
    title: str  # e.g. "Supply limit (Seattle)"
    coefs: dict[int, float]
    sense: str  # "<=", ">=", "=="
    rhs: float

    def activity(self, values: Sequence[float]) -> float:
        return sum(c * values[j] for j, c in self.coefs.items())

    def sides(self, values: Sequence[float]) -> tuple[float, float]:
        """Both sides of the row, each term moved to the side where it counts positively.

        ``ship - 9000 open <= 0`` gives (7000, 9000) for 7,000 shipped from an open center:
        the amount used and the amount available, which ``activity`` and ``rhs`` (-2000, 0)
        hide. The difference is always ``activity - rhs``.
        """
        left = max(0.0, -self.rhs)
        right = max(0.0, self.rhs)
        for j, c in self.coefs.items():
            if c > 0:
                left += c * values[j]
            else:
                right -= c * values[j]
        return left, right


@dataclass
class ConstantRow:
    constraint_id: str
    key: tuple[str, ...]
    label: str
    lhs_value: float
    sense: str
    satisfied: bool


@dataclass
class CompiledModel:
    name: str
    sense: str  # "maximize" | "minimize"
    objective_name: str
    variables: list[VarInstance]
    rows: list[RowInstance]
    objective: dict[int, float]
    objective_constant: float
    var_lookup: dict[tuple[str, tuple[str, ...]], int]
    constant_rows: list[ConstantRow] = field(default_factory=list)

    @property
    def n_integer(self) -> int:
        return sum(1 for v in self.variables if v.is_integer)

    @property
    def is_mip(self) -> bool:
        return self.n_integer > 0

    @property
    def problem_class(self) -> str:
        n_int = self.n_integer
        if n_int == 0:
            return "LP"
        if n_int < len(self.variables):
            return "MILP"
        if all(v.domain == "binary" for v in self.variables):
            return "BIP"
        return "IP"

    def objective_value(self, values: Sequence[float]) -> float:
        return self.objective_constant + sum(c * values[j] for j, c in self.objective.items())


def instance_label(name: str, key: tuple[str, ...]) -> str:
    return f"{name}[{', '.join(key)}]" if key else name


def instance_title(title: str, key: tuple[str, ...]) -> str:
    return f"{title} ({', '.join(key)})" if key else title


def sense_holds(lhs: float, sense: str, rhs: float, tol: float = 1e-9) -> bool:
    if sense == "<=":
        return lhs <= rhs + tol
    if sense == ">=":
        return lhs >= rhs - tol
    return abs(lhs - rhs) <= tol


@dataclass
class ParsedConstraint:
    id: str
    bindings: list[ast.Binding]
    lhs: ast.Node
    rhs: ast.Node


def compile_model(
    ir: ModelIR,
    symbols: SymbolTable,
    objective: ast.Node,
    constraints: list[ParsedConstraint],
) -> CompiledModel:
    """Expand every indexed variable / constraint into concrete instances."""
    variables: list[VarInstance] = []
    var_lookup: dict[tuple[str, tuple[str, ...]], int] = {}
    for v in ir.variables:
        info = symbols.vars[v.name]
        for key in symbols.keys(info.index_sets):
            idx = len(variables)
            var_lookup[(v.name, key)] = idx
            variables.append(
                VarInstance(
                    idx,
                    v.name,
                    key,
                    instance_label(v.name, key),
                    instance_title(v.label, key),
                    v.domain,
                    info.lower,
                    info.upper,
                    v.unit,
                )
            )

    evaluator = Evaluator(symbols, LinAlgebra(var_lookup))
    try:
        obj = evaluator.eval(objective, {})
    except EvaluationError as exc:
        raise CompileError(f"Objective: {exc}") from exc

    rows: list[RowInstance] = []
    constant_rows: list[ConstantRow] = []
    for pc in constraints:
        con = ir.constraint_by_id(pc.id)
        assert con is not None
        envs: list[Env] = list(evaluator.iter_env(pc.bindings, {})) if pc.bindings else [{}]
        for env in envs:
            key = tuple(env[b.index][0] for b in pc.bindings)
            try:
                diff = evaluator.algebra.sub(
                    evaluator.eval(pc.lhs, env), evaluator.eval(pc.rhs, env)
                )
            except EvaluationError as exc:
                raise CompileError(f"Constraint '{pc.id}'{_key_suffix(key)}: {exc}") from exc
            coefs = {j: c for j, c in diff.coefs.items() if abs(c) > COEF_EPS}
            label = instance_label(pc.id, key)
            if not coefs:
                constant_rows.append(
                    ConstantRow(
                        pc.id,
                        key,
                        label,
                        diff.const,
                        con.sense,
                        sense_holds(diff.const, con.sense, 0.0),
                    )
                )
                continue
            rows.append(
                RowInstance(
                    len(rows),
                    pc.id,
                    key,
                    label,
                    instance_title(con.name, key),
                    coefs,
                    con.sense,
                    -diff.const,
                )
            )

    return CompiledModel(
        name=ir.name,
        sense=ir.objective.sense,
        objective_name=ir.objective.name,
        variables=variables,
        rows=rows,
        objective={j: c for j, c in obj.coefs.items() if abs(c) > COEF_EPS},
        objective_constant=obj.const,
        var_lookup=var_lookup,
        constant_rows=constant_rows,
    )


def _key_suffix(key: tuple[str, ...]) -> str:
    return f"[{', '.join(key)}]" if key else ""
