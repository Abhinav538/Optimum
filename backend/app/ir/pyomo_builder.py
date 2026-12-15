"""IR -> Pyomo ConcreteModel (pure, deterministic, no code execution).

Sets, parameters, variables, the objective and every (possibly indexed)
constraint become the corresponding Pyomo components. Expressions are evaluated
by the shared :class:`~app.ir.semantics.Evaluator` with a Pyomo algebra, so the
Pyomo model is guaranteed to match the compiled instance model used elsewhere.

Model names are free to be anything the IR allows, ``load`` or ``name`` included: every
component gets a Pyomo-safe name from :func:`component_names`, so a name an attribute of
the Pyomo model already has is renamed (``load_``) rather than rejected.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from typing import Any

import pyomo.environ as pyo

from app.ir.semantics import Env, Evaluator, SymbolTable
from app.ir.validate import AnalyzedModel

_DOMAINS = {"continuous": pyo.Reals, "integer": pyo.Integers, "binary": pyo.Binary}


@dataclass
class PyomoBuild:
    model: pyo.ConcreteModel
    var_data: list[Any]  # aligned with compiled.variables
    con_data: list[Any]  # aligned with compiled.rows
    objective: Any


@lru_cache(maxsize=1)
def pyomo_reserved() -> frozenset[str]:
    """Attributes every Pyomo model already has (``name``, ``load``, ``_parent``...).

    A component cannot take one of these names: Pyomo refuses it.
    """
    model = pyo.ConcreteModel()
    return frozenset(set(dir(model)) | set(getattr(model, "_Block_reserved_words", ())))


@dataclass(frozen=True)
class ComponentNames:
    """Pyomo component names: each model name, renamed where Pyomo would refuse it."""

    symbols: dict[str, str]  # sets, parameters and variables
    constraints: dict[str, str]  # constraint id -> component name
    objective: str


def _claim(name: str, taken: set[str]) -> str:
    safe = name
    while safe in taken or safe in pyomo_reserved() or safe.startswith("__"):
        safe = f"c{safe}" if safe.startswith("__") else f"{safe}_"
    taken.add(safe)
    return safe


def component_names(analyzed: AnalyzedModel) -> ComponentNames:
    """Unique, Pyomo-safe names for every component of the model.

    Sets, parameters and variables keep their names unless Pyomo reserves them (``load`` ->
    ``load_``). Constraint ids only have to be unique among constraints, so one that repeats a
    set, parameter or variable name, or a Pyomo attribute, gets a ``_con`` suffix.
    """
    taken: set[str] = set()
    symbols = {name: _claim(name, taken) for name in analyzed.symbols.all_names()}
    constraints: dict[str, str] = {}
    for con in analyzed.ir.constraints:
        clash = con.id in symbols or con.id in pyomo_reserved()
        constraints[con.id] = _claim(f"{con.id}_con" if clash else con.id, taken)
    return ComponentNames(symbols, constraints, _claim("objective", taken))


def _index(key: tuple[str, ...]) -> Any:
    if not key:
        return None
    return key[0] if len(key) == 1 else key


class PyomoAlgebra:
    def __init__(self, model: pyo.ConcreteModel, names: dict[str, str]) -> None:
        self.model = model
        self.names = names

    def const(self, value: float) -> Any:
        return float(value)

    def var(self, name: str, key: tuple[str, ...]) -> Any:
        comp = self.model.component(self.names[name])
        return comp if not key else comp[_index(key)]

    def add(self, a: Any, b: Any) -> Any:
        return a + b

    def sub(self, a: Any, b: Any) -> Any:
        return a - b

    def neg(self, a: Any) -> Any:
        return -a

    def mul(self, a: Any, b: Any) -> Any:
        return a * b

    def div(self, a: Any, b: Any) -> Any:
        return a / b

    def total(self, terms: list[Any]) -> Any:
        return pyo.quicksum(terms, start=0.0)


def _declare_data(model: pyo.ConcreteModel, symbols: SymbolTable, names: dict[str, str]) -> None:
    for s in symbols.sets.values():
        model.add_component(
            names[s.name], pyo.Set(initialize=s.elements, ordered=True, doc=s.label)
        )
    for p in symbols.params.values():
        if not p.index_sets:
            model.add_component(
                names[p.name], pyo.Param(initialize=p.scalar, within=pyo.Reals, doc=p.label)
            )
        else:
            sets = [model.component(names[s]) for s in p.index_sets]
            data = {_index(k): v for k, v in p.data.items()}
            extra: dict[str, Any] = {} if p.default is None else {"default": p.default}
            model.add_component(
                names[p.name],
                pyo.Param(*sets, initialize=data, within=pyo.Reals, doc=p.label, **extra),
            )


def build_pyomo_model(analyzed: AnalyzedModel) -> PyomoBuild:
    ir, symbols, compiled = analyzed.ir, analyzed.symbols, analyzed.compiled
    model = pyo.ConcreteModel(name=ir.name)
    names = component_names(analyzed)
    _declare_data(model, symbols, names.symbols)

    var_data: list[Any] = []
    for v in ir.variables:
        info = symbols.vars[v.name]
        sets = [model.component(names.symbols[s]) for s in info.index_sets]
        model.add_component(
            names.symbols[v.name],
            pyo.Var(*sets, domain=_DOMAINS[v.domain], bounds=(info.lower, info.upper), doc=v.label),
        )
    for inst in compiled.variables:
        comp = model.component(names.symbols[inst.name])
        var_data.append(comp if not inst.key else comp[_index(inst.key)])

    evaluator: Evaluator[Any] = Evaluator(symbols, PyomoAlgebra(model, names.symbols))
    sense = pyo.maximize if ir.objective.sense == "maximize" else pyo.minimize
    objective = pyo.Objective(
        expr=evaluator.eval(analyzed.objective, {}), sense=sense, doc=ir.objective.name
    )
    model.add_component(names.objective, objective)

    constant_keys = {(c.constraint_id, c.key) for c in compiled.constant_rows}
    for pc in analyzed.constraints:
        con = ir.constraint_by_id(pc.id)
        assert con is not None

        def relation(env: Env, lhs: Any = pc.lhs, rhs: Any = pc.rhs, sense: str = con.sense) -> Any:
            left = evaluator.eval(lhs, env)
            right = evaluator.eval(rhs, env)
            if sense == "<=":
                return left <= right
            if sense == ">=":
                return left >= right
            return left == right

        name = names.constraints[pc.id]
        if not pc.bindings:
            if (pc.id, ()) in constant_keys:
                continue
            model.add_component(name, pyo.Constraint(expr=relation({}), doc=con.name))
            continue

        bindings = pc.bindings

        def rule(
            m: pyo.ConcreteModel,
            *idx: Any,
            _b: Any = bindings,
            _rel: Any = relation,
            _cid: str = pc.id,
        ) -> Any:
            env: Env = {b.index: (str(e), b.set_name) for b, e in zip(_b, idx, strict=True)}
            if (_cid, tuple(str(e) for e in idx)) in constant_keys:
                return pyo.Constraint.Skip
            return _rel(env)

        sets = [model.component(names.symbols[b.set_name]) for b in bindings]
        model.add_component(name, pyo.Constraint(*sets, rule=rule, doc=con.name))

    con_data: list[Any] = []
    for row in compiled.rows:
        comp = model.component(names.constraints[row.constraint_id])
        con_data.append(comp if not row.key else comp[_index(row.key)])
    return PyomoBuild(model, var_data, con_data, objective)
