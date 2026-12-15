"""IR -> a standalone Python script that builds the model in Pyomo and solves it with HiGHS.

The script mirrors the IR rather than the expanded rows: sets and parameters become plain Python
data, each constraint stays one indexed Pyomo constraint written with ``sum(...)``, so it reads
like a model a person would write. It is generated text only; the server never runs it.
"""

from __future__ import annotations

from app.export import pycode
from app.export.pycode import (
    WIDTH,
    Arg,
    ExprWriter,
    Names,
    call,
    comment_lines,
    comment_text,
    constant_keys,
    indent,
    py_number,
    py_str,
    returned,
    returned_dict,
    skip_test,
)
from app.ir.pyomo_builder import component_names, pyomo_reserved
from app.ir.semantics import VarInfo
from app.ir.validate import AnalyzedModel

TITLE = "Pyomo + HiGHS"


def filename(analyzed: AnalyzedModel) -> str:
    return f"{pycode.slug(analyzed.ir.name)}_pyomo.py"


def _domain(info: VarInfo) -> str:
    """``domain=...`` and, when needed, ``bounds=(...)`` for a Pyomo Var."""
    lower, upper = info.lower, info.upper
    if info.domain == "binary":
        if (lower is None or lower <= 0) and (upper is None or upper >= 1):
            return "domain=pyo.Binary"
        lo = max(lower or 0.0, 0.0)
        hi = min(1.0 if upper is None else upper, 1.0)
        return f"domain=pyo.Binary, bounds=({py_number(lo)}, {py_number(hi)})"
    base = "Reals" if info.domain == "continuous" else "Integers"
    if lower == 0 and upper is None:
        return f"domain=pyo.NonNegative{base}"
    lo_text = "None" if lower is None else py_number(lower)
    hi_text = "None" if upper is None else py_number(upper)
    return f"domain=pyo.{base}, bounds=({lo_text}, {hi_text})"


def pyomo_script(analyzed: AnalyzedModel) -> str:
    ir, symbols = analyzed.ir, analyzed.symbols
    names = Names(analyzed, avoid=pyomo_reserved())
    components = component_names(analyzed)
    con_names = components.constraints
    objective = names.fresh(components.objective)
    writer = ExprWriter(analyzed, names, lambda var: f"m.{names.symbol(var)}")

    body: list[str] = ["m = pyo.ConcreteModel(name=MODEL_NAME)"]
    if symbols.sets:
        body += ["", "# Index sets"]
        body += [
            f"m.{names.symbol(s)} = pyo.Set(initialize={names.symbol(s)})" for s in symbols.sets
        ]

    body += ["", "# Decision variables"]
    for v in ir.variables:
        info = symbols.vars[v.name]
        sets = "".join(f"m.{names.symbol(s)}, " for s in info.index_sets)
        note = comment_text(v.label + (f" ({v.unit})" if v.unit else ""))
        line = f"m.{names.symbol(v.name)} = pyo.Var({sets}{_domain(info)})"
        if note and len(line) + len(note) + 4 <= WIDTH:
            body.append(f"{line}  # {note}")
        else:
            body += [f"# {note}"] if note else []
            body.append(line)

    sense = "pyo.maximize" if ir.objective.sense == "maximize" else "pyo.minimize"
    goal = ir.objective.sense.capitalize()
    unit = f" ({ir.objective.unit})" if ir.objective.unit else ""
    body += ["", f"# {goal} {comment_text(ir.objective.name + unit)}"]
    terms = writer.terms(analyzed.objective, {})
    body += call(
        f"m.{objective} = pyo.Objective", [Arg(terms, "expr="), Arg([f"sense={sense}"])], 4
    )

    for pc in analyzed.constraints:
        con = ir.constraint_by_id(pc.id)
        assert con is not None
        about = comment_lines(
            con.name + (f": {con.explanation}" if con.explanation else ""), WIDTH - 4
        )
        skipped = constant_keys(analyzed, pc.id)
        body += ["", *about]
        if not pc.bindings:
            if skipped:
                body.append("# (No variables are left in this constraint; it always holds.)")
                continue
            relation = writer.relation(pc.lhs, con.sense, pc.rhs, {})
            head = f"m.{names.fresh(con_names[pc.id])} = pyo.Constraint"
            body += call(head, [Arg(relation, "expr=")], 4)
            continue

        scope = {b.index: b.set_name for b in pc.bindings}
        args = [names.index(b.index) for b in pc.bindings]
        sets = ", ".join(f"m.{names.symbol(b.set_name)}" for b in pc.bindings)
        body.append(f"@m.Constraint({sets})")
        body.append(f"def {names.fresh(con_names[pc.id])}(m, {', '.join(args)}):")
        if skipped:
            body.append(f"    if {skip_test(skipped, args)}:  # no variables left: always holds")
            body.append("        return pyo.Constraint.Skip")
        relation = writer.relation(pc.lhs, con.sense, pc.rhs, scope)
        body += indent(returned(relation, 8), 4)

    body += ["", "return m"]

    variables = [f"{py_str(v.name)}: m.{names.symbol(v.name)}" for v in ir.variables]
    file = filename(analyzed)
    lines = [
        *pycode.header(analyzed, "a Pyomo model solved with HiGHS", "pyomo highspy", file),
        "",
        "import argparse",
        "import json",
    ]
    if any(p.default is not None and len(p.index_sets) > 1 for p in symbols.params.values()):
        lines.append("from itertools import product")
    lines += [
        "",
        "import pyomo.environ as pyo",
        "",
        f"MODEL_NAME = {py_str(ir.name)}",
        f"OBJECTIVE_NAME = {py_str(ir.objective.name)}",
        "",
        pycode.section("data"),
        "",
        *pycode.data_lines(analyzed, names),
        "",
        pycode.section("model"),
        "",
        "",
    ]
    if pycode.uses_lags(analyzed):
        lines += [*pycode.LAG_HELPERS.strip("\n").splitlines(), "", ""]
    lines += [
        "def build_model():",
        '    """The model as a Pyomo ConcreteModel."""',
        *indent(body, 4),
        "",
        "",
        "def variables(m):",
        '    """Each decision variable of the model by its name."""',
        *indent(returned_dict(variables, 4), 4),
        "",
        "",
        pycode.section("solve"),
        "",
        _SOLVE.strip("\n")
        .replace("m.OBJECTIVE", f"m.{objective}")
        .replace("m.FEASIBILITY", f"m.{names.fresh('feasibility')}"),
        "",
        "",
        *pycode.LABEL_HELPER.strip("\n").splitlines(),
        "",
        "",
        *pycode.FORMAT_HELPERS.strip("\n").splitlines(),
        "",
        "",
        *_MAIN.strip("\n").splitlines(),
        "",
    ]
    return "\n".join(lines)


_SOLVE = '''
STATUS = {
    pyo.TerminationCondition.optimal: "optimal",
    pyo.TerminationCondition.infeasible: "infeasible",
    pyo.TerminationCondition.unbounded: "unbounded",
    pyo.TerminationCondition.infeasibleOrUnbounded: "infeasible_or_unbounded",
    pyo.TerminationCondition.maxTimeLimit: "time_limit",
}


def solve(m, time_limit=60.0):
    """Solve with HiGHS and return the status, the objective value and every variable's value."""
    solver = pyo.SolverFactory("highs")
    results = solver.solve(
        m, load_solutions=False, timelimit=time_limit, options={"mip_rel_gap": 1e-6}
    )
    condition = results.solver.termination_condition
    status = STATUS.get(condition, str(condition))
    if status == "infeasible_or_unbounded":
        status = settle(m, time_limit)
    found = len(results.solution) > 0
    if status == "time_limit" and found:
        status = "feasible"  # stopped at the time limit with a solution in hand
    result = {"status": status, "solver": "HiGHS", "objective": None, "values": None}
    if status in ("optimal", "feasible") and found:
        m.solutions.load_from(results)
        result["objective"] = pyo.value(m.OBJECTIVE)
        result["values"] = {
            label(name, index): 0.0 if data.value is None else data.value
            for name, var in variables(m).items()
            for index, data in var.items()
        }
    return result


def settle(m, time_limit):
    """HiGHS proved only that the model is infeasible or unbounded. Solving again without the
    objective decides: if any point satisfies the constraints, the objective is unbounded."""
    m.OBJECTIVE.deactivate()
    m.FEASIBILITY = pyo.Objective(expr=0)  # any point that satisfies the constraints
    try:
        results = pyo.SolverFactory("highs").solve(m, load_solutions=False, timelimit=time_limit)
    finally:
        m.del_component(m.FEASIBILITY)
        m.OBJECTIVE.activate()
    condition = results.solver.termination_condition
    if condition == pyo.TerminationCondition.optimal:
        return "unbounded"
    if condition == pyo.TerminationCondition.infeasible:
        return "infeasible"
    return "infeasible_or_unbounded"
'''

_MAIN = """
def main():
    parser = argparse.ArgumentParser(description=f"Solve the model {MODEL_NAME!r} with HiGHS.")
    parser.add_argument("--json", action="store_true", help="print the result as JSON")
    parser.add_argument("--time-limit", type=float, default=60.0, help="seconds (default 60)")
    args = parser.parse_args()
    result = solve(build_model(), args.time_limit)
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        report(result)


if __name__ == "__main__":
    main()
"""
