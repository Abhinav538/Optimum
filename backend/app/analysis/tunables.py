"""Sliders: the numbers a user can tune without re-prompting.

A *tunable* is a constraint right-hand side or an objective coefficient. It
points either at parameter data (``labor_hours``, ``supply[Seattle]``) or at a
numeric literal inside an expression string (the ``160`` in ``"2*x + y <= 160"``).

The UI never edits IR strings itself: it sends ``{tunable_id: value}`` overrides
together with the *base* IR, and :func:`apply_overrides` produces the effective
IR on the server. That keeps the JSON editor, LaTeX and exports consistent.
"""

from __future__ import annotations

import math
from typing import Literal

from pydantic import BaseModel

from app.ir import expr as ast
from app.ir.schema import ModelIR, ParamEntry
from app.ir.semantics import SymbolTable
from app.ir.validate import AnalyzedModel

MAX_TUNABLES = 60


class ParamTarget(BaseModel):
    type: Literal["param"] = "param"
    param: str
    key: list[str]


class LiteralTarget(BaseModel):
    type: Literal["literal"] = "literal"
    path: str  # JSON pointer to an expression string
    start: int
    end: int


class Tunable(BaseModel):
    id: str
    kind: Literal["rhs", "objective"]
    label: str
    unit: str | None = None
    value: float  # current value (the slider override when one was applied)
    original: float  # value in the base model, for the reset control
    min: float
    max: float
    step: float
    integer: bool
    target: ParamTarget | LiteralTarget
    constraint_ids: list[str]


def _nice_step(span: float) -> float:
    raw = span / 200 if span > 0 else 1.0
    exp = math.floor(math.log10(raw))
    for m in (1, 2, 5, 10):
        if m * 10**exp >= raw:
            return float(m * 10**exp)
    return float(10 ** (exp + 1))


def slider_range(value: float) -> tuple[float, float, float, bool]:
    integer = float(value).is_integer()
    if value > 0:
        lo, hi = 0.0, value * 2
    elif value < 0:
        lo, hi = value * 2, 0.0
    else:
        lo, hi = 0.0, 10.0
    step = _nice_step(hi - lo)
    if integer:
        step = 1.0 if hi - lo <= 1000 else max(1.0, round(step))
    if integer:
        hi = math.ceil(hi)
        lo = math.floor(lo)
    return lo, hi, step, integer


def _term_parts(node: ast.Node) -> list[ast.Node]:
    """Additive terms of an expression (signs are irrelevant for locating data)."""
    node = ast.unparen(node)
    if isinstance(node, ast.BinOp) and node.op in "+-":
        return _term_parts(node.left) + _term_parts(node.right)
    if isinstance(node, ast.Neg):
        return _term_parts(node.operand)
    return [node]


def _factors(node: ast.Node) -> list[ast.Node]:
    node = ast.unparen(node)
    if isinstance(node, ast.BinOp) and node.op == "*":
        return _factors(node.left) + _factors(node.right)
    return [node]


class _Collector:
    def __init__(self, analyzed: AnalyzedModel) -> None:
        self.ir = analyzed.ir
        self.symbols: SymbolTable = analyzed.symbols
        self.items: dict[str, Tunable] = {}

    def add_param(
        self,
        name: str,
        key: tuple[str, ...],
        kind: Literal["rhs", "objective"],
        constraint_id: str | None,
    ) -> None:
        param = self.symbols.params[name]
        value = param.lookup(key)
        if value is None:
            return
        tid = f"param:{name}" + (f"[{','.join(key)}]" if key else "")
        if tid in self.items:
            if constraint_id and constraint_id not in self.items[tid].constraint_ids:
                self.items[tid].constraint_ids.append(constraint_id)
            return
        lo, hi, step, integer = slider_range(value)
        label = param.label + (f" ({', '.join(key)})" if key else "")
        self.items[tid] = Tunable(
            id=tid,
            kind=kind,
            label=label,
            unit=param.unit,
            value=value,
            original=value,
            min=lo,
            max=hi,
            step=step,
            integer=integer,
            target=ParamTarget(param=name, key=list(key)),
            constraint_ids=[constraint_id] if constraint_id else [],
        )

    def add_literal(
        self,
        path: str,
        num: ast.Num,
        kind: Literal["rhs", "objective"],
        label: str,
        unit: str | None,
        constraint_id: str | None,
    ) -> None:
        tid = f"lit:{path}:{num.start}"
        lo, hi, step, integer = slider_range(num.value)
        self.items[tid] = Tunable(
            id=tid,
            kind=kind,
            label=label,
            unit=unit,
            value=num.value,
            original=num.value,
            min=lo,
            max=hi,
            step=step,
            integer=integer,
            target=LiteralTarget(path=path, start=num.start, end=num.end),
            constraint_ids=[constraint_id] if constraint_id else [],
        )

    def param_keys(self, ref: ast.Ref, bindings: list[ast.Binding]) -> list[tuple[str, ...]]:
        """Concrete keys of an (indexed) parameter reference across the given bindings."""
        info = self.symbols.params[ref.name]
        if not info.index_sets:
            return [()]
        envs: list[dict[str, str]] = [{}]
        for b in bindings:
            envs = [
                {**env, b.index: e} for env in envs for e in self.symbols.sets[b.set_name].elements
            ]
        keys: list[tuple[str, ...]] = []
        for env in envs:
            key: list[str] = []
            for tok in ref.indices or ():
                if tok.offset:
                    return []
                key.append(env.get(tok.text, tok.text) if not tok.quoted else tok.text)
            if tuple(key) not in keys:
                keys.append(tuple(key))
        return keys


def find_tunables(analyzed: AnalyzedModel) -> list[Tunable]:
    c = _Collector(analyzed)
    ir = analyzed.ir

    for pc in analyzed.constraints:
        con = ir.constraint_by_id(pc.id)
        assert con is not None
        path = f"/constraints/{ir.constraints.index(con)}/rhs"
        rhs = ast.unparen(pc.rhs)
        if isinstance(rhs, ast.Num):
            unit = _rhs_unit(c.symbols, pc.lhs)
            c.add_literal(path, rhs, "rhs", con.name, unit, con.id)
        elif isinstance(rhs, ast.Ref) and rhs.name in c.symbols.params:
            for key in c.param_keys(rhs, pc.bindings):
                c.add_param(rhs.name, key, "rhs", con.id)

    _walk_objective(c, analyzed.objective, [])
    return list(c.items.values())[:MAX_TUNABLES]


def _walk_objective(c: _Collector, node: ast.Node, bindings: list[ast.Binding]) -> None:
    for term in _term_parts(node):
        if isinstance(term, ast.Sum):
            _walk_objective(c, term.body, bindings + list(term.bindings))
        else:
            _objective_term(c, term, bindings)


def _objective_term(c: _Collector, term: ast.Node, bindings: list[ast.Binding]) -> None:
    factors = _factors(term)
    var_refs = [f for f in factors if isinstance(f, ast.Ref) and f.name in c.symbols.vars]
    if len(var_refs) != 1:
        return
    var = c.symbols.vars[var_refs[0].name]
    numbers = [f for f in factors if isinstance(f, ast.Num)]
    params = [f for f in factors if isinstance(f, ast.Ref) and f.name in c.symbols.params]
    if params:
        for p in params:
            for key in c.param_keys(p, bindings):
                c.add_param(p.name, key, "objective", None)
    elif len(numbers) == 1 and not var.index_sets:
        c.add_literal(
            "/objective/expression",
            numbers[0],
            "objective",
            f"Objective coefficient of {var.label}",
            None,
            None,
        )


def _rhs_unit(symbols: SymbolTable, lhs: ast.Node) -> str | None:
    units = set()
    for term in _term_parts(lhs):
        for f in _factors(term):
            if isinstance(f, ast.Ref) and f.name in symbols.vars:
                units.add(symbols.vars[f.name].unit)
    return units.pop() if len(units) == 1 else None


# ----------------------------------------------------------------------------- apply


def format_number(value: float) -> str:
    if float(value).is_integer() and abs(value) < 1e15:
        return str(int(value))
    return f"{value:.10g}"


def apply_overrides(
    ir: ModelIR, tunables: list[Tunable], overrides: dict[str, float]
) -> tuple[ModelIR, list[str]]:
    """Return the IR with ``overrides`` applied, plus the ids that were ignored."""
    by_id = {t.id: t for t in tunables}
    data = ir.model_copy(deep=True)
    ignored: list[str] = []
    literal_edits: dict[str, list[tuple[int, int, str]]] = {}
    for tid, value in overrides.items():
        tunable = by_id.get(tid)
        if tunable is None or not math.isfinite(value):
            ignored.append(tid)
            continue
        target = tunable.target
        if isinstance(target, ParamTarget):
            param = data.param_by_name(target.param)
            if param is None:
                ignored.append(tid)
                continue
            if not target.key:
                param.value = float(value)
            else:
                entry = next((e for e in param.entries if e.key == target.key), None)
                if entry is None:
                    param.entries.append(ParamEntry(key=list(target.key), value=float(value)))
                else:
                    entry.value = float(value)
        else:
            literal_edits.setdefault(target.path, []).append(
                (target.start, target.end, format_number(value))
            )

    for path, edits in literal_edits.items():
        _, section, *rest = path.split("/")
        if section == "objective":
            text = data.objective.expression
            for start, end, new in sorted(edits, reverse=True):
                text = text[:start] + new + text[end:]
            data.objective.expression = text
        elif section == "constraints":
            con = data.constraints[int(rest[0])]
            field = rest[1]
            text = getattr(con, field)
            for start, end, new in sorted(edits, reverse=True):
                text = text[:start] + new + text[end:]
            setattr(con, field, text)
    return data, ignored
