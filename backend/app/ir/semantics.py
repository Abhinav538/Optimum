"""Symbol resolution, type/linearity checking and evaluation of IR expressions.

Two jobs live here:

* ``check_expression`` walks an AST and reports *structured issues* (undefined
  symbols, index type mismatches, nonlinear products, ...). It never raises.
* ``evaluate`` instantiates an AST for concrete index values using a pluggable
  :class:`Algebra`. The same evaluator produces sparse linear rows
  (``app.ir.compiler``) and Pyomo expressions (``app.ir.pyomo_builder``), so the
  two can never disagree about what an expression means.
"""

from __future__ import annotations

import difflib
import itertools
import math
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Generic, Protocol, TypeVar

from app.ir import expr as ast
from app.ir.issues import Issue, error, warning
from app.ir.schema import ModelIR

T = TypeVar("T")

# Words the expression language itself uses. Every other name is fine: the Pyomo builder and
# the exported scripts rename what they cannot use as is (``load`` becomes ``load_`` on a
# Pyomo model), so a model never has to avoid Python or Pyomo vocabulary.
_EXPRESSION_KEYWORDS = frozenset({"sum", "in"})


# An indexed parameter may have at most this many keys (the product of its sets' sizes).
MAX_PARAM_KEYS = 200_000


@lru_cache(maxsize=1)
def reserved_names() -> frozenset[str]:
    return _EXPRESSION_KEYWORDS


def is_reserved(name: str) -> bool:
    """The expression keywords, plus every dunder name.

    Dunder names (``__proto__``, ``__dict__``) are special to the Python and JavaScript objects
    model names end up in; no real model needs one.
    """
    return name in _EXPRESSION_KEYWORDS or (len(name) > 4 and name[:2] == name[-2:] == "__")


def _rename_hint(name: str) -> str:
    stripped = name.strip("_")
    return stripped if stripped and not is_reserved(stripped) else f"{stripped or 'value'}_1"


# --------------------------------------------------------------------------- symbols


@dataclass
class SetInfo:
    name: str
    label: str
    elements: list[str]
    position: dict[str, int]


@dataclass
class ParamInfo:
    name: str
    label: str
    unit: str | None
    index_sets: tuple[str, ...]
    scalar: float | None
    data: dict[tuple[str, ...], float]
    default: float | None

    def lookup(self, key: tuple[str, ...]) -> float | None:
        if not self.index_sets:
            return self.scalar
        value = self.data.get(key)
        return self.default if value is None else value


@dataclass
class VarInfo:
    name: str
    label: str
    unit: str | None
    index_sets: tuple[str, ...]
    domain: str
    lower: float | None
    upper: float | None


@dataclass
class SymbolTable:
    sets: dict[str, SetInfo] = field(default_factory=dict)
    params: dict[str, ParamInfo] = field(default_factory=dict)
    vars: dict[str, VarInfo] = field(default_factory=dict)

    def kind(self, name: str) -> str | None:
        if name in self.vars:
            return "variable"
        if name in self.params:
            return "parameter"
        if name in self.sets:
            return "set"
        return None

    def all_names(self) -> list[str]:
        return [*self.sets, *self.params, *self.vars]

    def index_sets_of(self, name: str) -> tuple[str, ...]:
        if name in self.vars:
            return self.vars[name].index_sets
        if name in self.params:
            return self.params[name].index_sets
        return ()

    def keys(self, set_names: Sequence[str]) -> Iterator[tuple[str, ...]]:
        """Cartesian product of the elements of ``set_names`` (in order)."""
        pools = [self.sets[s].elements for s in set_names]
        return itertools.product(*pools)


def build_symbol_table(ir: ModelIR, issues: list[Issue]) -> SymbolTable:
    """Build the symbol table, reporting definition-level problems into ``issues``."""
    table = SymbolTable()
    seen: dict[str, str] = {}

    def claim(name: str, kind: str, path: str) -> bool:
        if is_reserved(name):
            hint = _rename_hint(name) if name.startswith("_") else f"{name}_"
            issues.append(
                error(
                    "RESERVED_NAME",
                    f"'{name}' is a reserved word; rename this {kind} (for example '{hint}').",
                    f"{path}/name",
                )
            )
        if name in seen:
            issues.append(
                error(
                    "DUPLICATE_NAME", f"'{name}' is already used by a {seen[name]}.", f"{path}/name"
                )
            )
            return False
        seen[name] = kind
        return True

    for i, s in enumerate(ir.sets):
        path = f"/sets/{i}"
        if not claim(s.name, "set", path):
            continue
        if not s.elements:
            issues.append(
                error("EMPTY_SET", f"Set '{s.name}' has no elements.", f"{path}/elements")
            )
        dupes = sorted({e for e in s.elements if s.elements.count(e) > 1})
        if dupes:
            issues.append(
                error(
                    "DUPLICATE_ELEMENT",
                    f"Set '{s.name}' lists {', '.join(dupes)} more than once.",
                    f"{path}/elements",
                )
            )
        table.sets[s.name] = SetInfo(
            s.name, s.label, list(s.elements), {e: k for k, e in enumerate(s.elements)}
        )

    def check_index_sets(index_sets: list[str], path: str) -> bool:
        ok = True
        for k, set_name in enumerate(index_sets):
            if set_name not in table.sets:
                issues.append(
                    error(
                        "UNDEFINED_SET",
                        f"Unknown set '{set_name}'.{_suggest(set_name, list(table.sets))}",
                        f"{path}/index_sets/{k}",
                    )
                )
                ok = False
        return ok

    for i, p in enumerate(ir.parameters):
        path = f"/parameters/{i}"
        if not claim(p.name, "parameter", path):
            continue
        sets_ok = check_index_sets(p.index_sets, path)
        data: dict[tuple[str, ...], float] = {}
        if not p.index_sets:
            if p.value is None:
                issues.append(
                    error(
                        "PARAM_MISSING_VALUE",
                        f"Scalar parameter '{p.name}' has no value.",
                        f"{path}/value",
                    )
                )
            elif not math.isfinite(p.value):
                issues.append(
                    error("NON_FINITE", f"'{p.name}' must be a finite number.", f"{path}/value")
                )
            if p.entries:
                issues.append(
                    warning(
                        "SCALAR_WITH_ENTRIES",
                        f"'{p.name}' is scalar, so its entries are ignored.",
                        f"{path}/entries",
                    )
                )
        elif sets_ok:
            dims = len(p.index_sets)
            for k, entry in enumerate(p.entries):
                epath = f"{path}/entries/{k}"
                key = tuple(entry.key)
                if len(key) != dims:
                    issues.append(
                        error(
                            "PARAM_BAD_KEY",
                            f"'{p.name}' is indexed by {dims} set(s) but this key has {len(key)} element(s).",
                            f"{epath}/key",
                        )
                    )
                    continue
                bad = [
                    f"'{el}' is not in {sn}"
                    for el, sn in zip(key, p.index_sets, strict=True)
                    if el not in table.sets[sn].position
                ]
                if bad:
                    issues.append(
                        error(
                            "PARAM_BAD_KEY",
                            f"{p.name}[{', '.join(key)}]: {'; '.join(bad)}.",
                            f"{epath}/key",
                        )
                    )
                    continue
                if not math.isfinite(entry.value):
                    issues.append(
                        error(
                            "NON_FINITE",
                            f"{p.name}[{', '.join(key)}] must be finite.",
                            f"{epath}/value",
                        )
                    )
                    continue
                if key in data:
                    issues.append(
                        warning(
                            "DUPLICATE_KEY",
                            f"{p.name}[{', '.join(key)}] is given twice; the last value wins.",
                            epath,
                        )
                    )
                data[key] = entry.value
            n_keys = math.prod(len(table.sets[sn].elements) for sn in p.index_sets)
            if n_keys > MAX_PARAM_KEYS:
                issues.append(
                    error(
                        "SIZE_LIMIT",
                        f"'{p.name}' is indexed by {n_keys:,} keys (limit {MAX_PARAM_KEYS:,}).",
                        f"{path}/index_sets",
                    )
                )
            elif p.default is None:
                missing = [key for key in table.keys(p.index_sets) if key not in data]
                if missing:
                    shown = ", ".join(f"[{', '.join(k)}]" for k in missing[:4])
                    more = f" and {len(missing) - 4} more" if len(missing) > 4 else ""
                    issues.append(
                        error(
                            "PARAM_MISSING_VALUE",
                            f"'{p.name}' has no value for {shown}{more}.",
                            f"{path}/entries",
                            hint="List every key, or set 'default' for keys that share a value (often 0).",
                        )
                    )
            if p.value is not None:
                issues.append(
                    warning(
                        "INDEXED_WITH_VALUE",
                        f"'{p.name}' is indexed, so 'value' is ignored (use 'default' for missing keys).",
                        f"{path}/value",
                    )
                )
        table.params[p.name] = ParamInfo(
            p.name, p.label, p.unit, tuple(p.index_sets), p.value, data, p.default
        )

    for i, v in enumerate(ir.variables):
        path = f"/variables/{i}"
        if not claim(v.name, "variable", path):
            continue
        check_index_sets(v.index_sets, path)
        lower, upper = v.lower_bound, v.upper_bound
        if v.domain == "binary":
            lower = 0.0 if lower is None else max(0.0, lower)
            upper = 1.0 if upper is None else min(1.0, upper)
        if lower is not None and upper is not None and lower > upper:
            issues.append(
                error(
                    "BOUNDS_INVALID",
                    f"'{v.name}' has lower bound {lower:g} above its upper bound {upper:g}.",
                    f"{path}/lower_bound",
                )
            )
        for bound_name, bound in (("lower_bound", v.lower_bound), ("upper_bound", v.upper_bound)):
            if bound is not None and not math.isfinite(bound):
                issues.append(
                    error(
                        "NON_FINITE",
                        f"Use null instead of infinity for an absent bound on '{v.name}'.",
                        f"{path}/{bound_name}",
                    )
                )
        table.vars[v.name] = VarInfo(
            v.name, v.label, v.unit, tuple(v.index_sets), v.domain, lower, upper
        )
    return table


def _suggest(name: str, candidates: list[str]) -> str:
    match = difflib.get_close_matches(name, candidates, n=1, cutoff=0.6)
    return f" Did you mean '{match[0]}'?" if match else ""


# ------------------------------------------------------------------------- checking

Scope = dict[str, str]  # bound index name -> set name


@dataclass
class ExprInfo:
    degree: int = 0  # 0 constant, 1 linear, 2 nonlinear (already reported)
    variables: set[str] = field(default_factory=set)
    parameters: set[str] = field(default_factory=set)
    indices: set[str] = field(default_factory=set)
    ok: bool = True

    def merge(self, other: ExprInfo) -> None:
        self.variables |= other.variables
        self.parameters |= other.parameters
        self.indices |= other.indices
        self.ok = self.ok and other.ok


class _Checker:
    def __init__(self, symbols: SymbolTable, path: str, issues: list[Issue]) -> None:
        self.symbols = symbols
        self.path = path
        self.issues = issues

    def report(
        self,
        code: str,
        message: str,
        node: object,
        *,
        severity: str = "error",
        hint: str | None = None,
    ) -> None:
        start = getattr(node, "start", None)
        end = getattr(node, "end", None)
        maker = error if severity == "error" else warning
        self.issues.append(maker(code, message, self.path, start=start, end=end, hint=hint))

    def check(self, node: ast.Node, scope: Scope) -> ExprInfo:
        if isinstance(node, ast.Num):
            return ExprInfo()
        if isinstance(node, ast.Paren):
            return self.check(node.inner, scope)
        if isinstance(node, ast.Neg):
            return self.check(node.operand, scope)
        if isinstance(node, ast.BinOp):
            return self._binop(node, scope)
        if isinstance(node, ast.Sum):
            return self._sum(node, scope)
        return self._ref(node, scope)

    def _binop(self, node: ast.BinOp, scope: Scope) -> ExprInfo:
        left = self.check(node.left, scope)
        right = self.check(node.right, scope)
        out = ExprInfo()
        out.merge(left)
        out.merge(right)
        if node.op in "+-":
            out.degree = max(left.degree, right.degree)
        elif node.op == "*":
            if left.degree >= 1 and right.degree >= 1:
                if left.degree == 1 and right.degree == 1:
                    lv = ", ".join(sorted(left.variables)) or "a variable"
                    rv = ", ".join(sorted(right.variables)) or "a variable"
                    self.report(
                        "NONLINEAR",
                        f"Multiplying {lv} by {rv} makes the model nonlinear.",
                        node,
                        hint="A linear model can only multiply variables by numbers or parameters.",
                    )
                out.degree = 2
                out.ok = False
            else:
                out.degree = left.degree + right.degree
        else:  # division
            if right.degree >= 1:
                if right.degree == 1:
                    self.report(
                        "NONLINEAR",
                        "Dividing by an expression that contains variables makes the model nonlinear.",
                        node,
                        hint="Multiply both sides of the constraint by the denominator instead.",
                    )
                out.degree = 2
                out.ok = False
            else:
                out.degree = left.degree
                denominator = ast.unparen(node.right)
                if isinstance(denominator, ast.Num) and denominator.value == 0:
                    self.report("DIVISION_BY_ZERO", "Division by zero.", node)
                    out.ok = False
        return out

    def _sum(self, node: ast.Sum, scope: Scope) -> ExprInfo:
        inner_scope = dict(scope)
        ok = True
        for binding in node.bindings:
            ok = self._bind(binding, inner_scope) and ok
        body = self.check(node.body, inner_scope)
        if not ok:
            body.ok = False
        for binding in node.bindings:
            if binding.index in inner_scope and binding.index not in body.indices:
                self.report(
                    "UNUSED_INDEX",
                    f"sum over '{binding.index}' never uses '{binding.index}', so it just multiplies the body "
                    f"by the size of {binding.set_name}.",
                    binding,
                    severity="warning",
                )
        body.indices -= {b.index for b in node.bindings}
        return body

    def _bind(self, binding: ast.Binding, scope: Scope) -> bool:
        if binding.set_name not in self.symbols.sets:
            self.report(
                "UNDEFINED_SET",
                f"Unknown set '{binding.set_name}'.{_suggest(binding.set_name, list(self.symbols.sets))}",
                binding,
            )
            return False
        if binding.index in scope:
            self.report(
                "SHADOWED_INDEX",
                f"Index '{binding.index}' is already bound; pick another letter.",
                binding,
            )
            return False
        if self.symbols.kind(binding.index) is not None or is_reserved(binding.index):
            self.report(
                "NAME_CLASH",
                f"Index '{binding.index}' has the same name as a {self.symbols.kind(binding.index) or 'reserved word'}.",
                binding,
            )
            return False
        scope[binding.index] = binding.set_name
        return True

    def _ref(self, node: ast.Ref, scope: Scope) -> ExprInfo:
        info = ExprInfo()
        kind = self.symbols.kind(node.name)
        if kind is None:
            if node.name in scope:
                self.report(
                    "INDEX_AS_VALUE",
                    f"Index '{node.name}' is a set element, not a number, so it cannot appear as a value.",
                    node,
                )
            else:
                self.report(
                    "UNDEFINED_SYMBOL",
                    f"Unknown name '{node.name}'.{_suggest(node.name, self.symbols.all_names())}",
                    node,
                    hint="Declare it under 'variables' or 'parameters'.",
                )
            info.ok = False
            return info
        if kind == "set":
            self.report(
                "TYPE_MISMATCH", f"'{node.name}' is a set; it cannot be used as a number.", node
            )
            info.ok = False
            return info

        expected = self.symbols.index_sets_of(node.name)
        if kind == "variable":
            info.degree = 1
            info.variables.add(node.name)
        else:
            info.parameters.add(node.name)

        given = node.indices or ()
        if node.indices is None and expected:
            pretty = ", ".join(expected)
            self.report(
                "INDEX_ARITY",
                f"'{node.name}' is indexed by ({pretty}); write {node.name}[...] with {len(expected)} index(es).",
                node,
            )
            info.ok = False
            return info
        if len(given) != len(expected):
            what = f"indexed by ({', '.join(expected)})" if expected else "not indexed"
            self.report(
                "INDEX_ARITY",
                f"'{node.name}' is {what} but {len(given)} index(es) were given.",
                node,
            )
            info.ok = False
            return info
        for tok, set_name in zip(given, expected, strict=True):
            if not self._index(tok, set_name, node.name, scope):
                info.ok = False
            elif not tok.quoted and tok.text in scope:
                info.indices.add(tok.text)
        return info

    def _index(self, tok: ast.IndexTok, expected_set: str, owner: str, scope: Scope) -> bool:
        if expected_set not in self.symbols.sets:
            return False  # already reported at the declaration
        target = self.symbols.sets[expected_set]
        if not tok.quoted and tok.text in scope:
            bound_set = scope[tok.text]
            if bound_set != expected_set:
                bound_elements = self.symbols.sets[bound_set].elements
                if not set(bound_elements) <= set(target.elements):
                    self.report(
                        "INDEX_TYPE_MISMATCH",
                        f"'{tok.text}' ranges over {bound_set}, but this position of '{owner}' expects {expected_set}.",
                        tok,
                    )
                    return False
            if tok.text in target.position:
                self.report(
                    "AMBIGUOUS_INDEX",
                    f"'{tok.text}' is both a bound index and an element of {expected_set}; the index wins. "
                    f"Quote the element ('{tok.text}') if you meant it.",
                    tok,
                    severity="warning",
                )
            return True
        if tok.offset:
            self.report(
                "BAD_OFFSET",
                f"Offsets like {tok.text}{tok.offset:+d} only work on bound indices (from forall or sum).",
                tok,
            )
            return False
        if tok.text in target.position:
            return True
        if not tok.quoted and len(tok.text) <= 2 and tok.text.islower():
            self.report(
                "UNDEFINED_INDEX",
                f"Index '{tok.text}' is not bound. Add it to the constraint's forall (e.g. '{tok.text} in "
                f"{expected_set}') or to a sum(...).",
                tok,
            )
        else:
            self.report(
                "UNKNOWN_ELEMENT",
                f"'{tok.text}' is not an element of {expected_set}.{_suggest(tok.text, target.elements)}",
                tok,
            )
        return False


def check_expression(
    node: ast.Node, scope: Scope, symbols: SymbolTable, path: str, issues: list[Issue]
) -> ExprInfo:
    return _Checker(symbols, path, issues).check(node, scope)


def check_bindings(
    bindings: Sequence[ast.Binding], symbols: SymbolTable, path: str, issues: list[Issue]
) -> Scope | None:
    """Validate a ``forall`` binding list; returns the scope or None when invalid."""
    checker = _Checker(symbols, path, issues)
    scope: Scope = {}
    ok = True
    for binding in bindings:
        ok = checker._bind(binding, scope) and ok
    return scope if ok else None


# ------------------------------------------------------------------------ evaluation


class Algebra(Protocol[T]):
    """Operations an evaluator needs; implemented by sparse rows and by Pyomo."""

    def const(self, value: float) -> T: ...
    def var(self, name: str, key: tuple[str, ...]) -> T: ...
    def add(self, a: T, b: T) -> T: ...
    def sub(self, a: T, b: T) -> T: ...
    def neg(self, a: T) -> T: ...
    def mul(self, a: T, b: T) -> T: ...
    def div(self, a: T, b: T) -> T: ...
    def total(self, terms: list[T]) -> T: ...


class EvaluationError(ValueError):
    pass


Env = dict[str, tuple[str, str]]  # index name -> (element, set name)


# Upper bound on the terms one model may expand to (sum bodies evaluated, summed over every
# constraint instance). Variable and constraint counts are capped before compiling, but a sum
# over large sets inside a single row could otherwise expand to billions of terms.
MAX_EXPANSION_TERMS = 2_000_000


@dataclass
class Evaluator(Generic[T]):
    symbols: SymbolTable
    algebra: Algebra[T]
    budget: int = MAX_EXPANSION_TERMS
    spent: int = 0

    def eval(self, node: ast.Node, env: Env) -> T:
        alg = self.algebra
        if isinstance(node, ast.Num):
            return alg.const(node.value)
        if isinstance(node, ast.Paren):
            return self.eval(node.inner, env)
        if isinstance(node, ast.Neg):
            return alg.neg(self.eval(node.operand, env))
        if isinstance(node, ast.BinOp):
            left = self.eval(node.left, env)
            right = self.eval(node.right, env)
            if node.op == "+":
                return alg.add(left, right)
            if node.op == "-":
                return alg.sub(left, right)
            if node.op == "*":
                return alg.mul(left, right)
            return alg.div(left, right)
        if isinstance(node, ast.Sum):
            terms = [self.eval(node.body, inner) for inner in self.iter_env(node.bindings, env)]
            return alg.total(terms)
        return self._ref(node, env)

    def iter_env(self, bindings: Sequence[ast.Binding], env: Env) -> Iterator[Env]:
        pools = [
            [(b.index, e, b.set_name) for e in self.symbols.sets[b.set_name].elements]
            for b in bindings
        ]
        self.spent += math.prod(len(pool) for pool in pools)
        if self.spent > self.budget:
            raise EvaluationError(
                f"The model expands to more than {self.budget:,} terms; use smaller sets."
            )
        for combo in itertools.product(*pools):
            inner = dict(env)
            for index, element, set_name in combo:
                inner[index] = (element, set_name)
            yield inner

    def resolve_key(self, node: ast.Ref, env: Env) -> tuple[str, ...] | None:
        """Concrete key for a reference, or None if a lagged index falls off its set."""
        key: list[str] = []
        for tok in node.indices or ():
            if not tok.quoted and tok.text in env:
                element, set_name = env[tok.text]
                if tok.offset:
                    info = self.symbols.sets[set_name]
                    pos = info.position[element] + tok.offset
                    if pos < 0 or pos >= len(info.elements):
                        return None
                    element = info.elements[pos]
                key.append(element)
            else:
                key.append(tok.text)
        return tuple(key)

    def _ref(self, node: ast.Ref, env: Env) -> T:
        key = self.resolve_key(node, env)
        if key is None:  # out-of-range lag: the term is zero (e.g. no inventory before period 1)
            return self.algebra.const(0.0)
        if node.name in self.symbols.vars:
            return self.algebra.var(node.name, key)
        param = self.symbols.params.get(node.name)
        if param is None:
            raise EvaluationError(f"Unknown name '{node.name}'.")
        value = param.lookup(key)
        if value is None:
            raise EvaluationError(f"No value for {node.name}[{', '.join(key)}].")
        return self.algebra.const(value)
