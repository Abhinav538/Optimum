"""IR -> a standalone Python script that builds the model with OR-Tools' linear solver wrapper.

Linear programs default to GLOP; models with integer variables default to SCIP (bundled with
OR-Tools). ``--solver`` picks another backend, CP-SAT for all-integer models for example. Like the
Pyomo export, it is generated text only; the server never runs it.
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
    returned_dict,
    skip_test,
)
from app.ir.semantics import VarInfo
from app.ir.validate import AnalyzedModel

TITLE = "OR-Tools"


def filename(analyzed: AnalyzedModel) -> str:
    return f"{pycode.slug(analyzed.ir.name)}_ortools.py"


def default_solver(analyzed: AnalyzedModel) -> str:
    return "SCIP" if analyzed.compiled.is_mip else "GLOP"


def _bound(value: float | None, infinite: str) -> str:
    return infinite if value is None else py_number(value)


def _new_var(info: VarInfo, name: str) -> str:
    """``solver.IntVar(0, inf, name)`` and friends."""
    lower, upper = info.lower, info.upper
    if info.domain == "binary":
        if (lower is None or lower <= 0) and (upper is None or upper >= 1):
            return f"solver.BoolVar({name})"
        lo = max(lower or 0.0, 0.0)
        hi = min(1.0 if upper is None else upper, 1.0)
        return f"solver.IntVar({py_number(lo)}, {py_number(hi)}, {name})"
    make = "NumVar" if info.domain == "continuous" else "IntVar"
    return f"solver.{make}({_bound(lower, '-inf')}, {_bound(upper, 'inf')}, {name})"


def ortools_script(analyzed: AnalyzedModel) -> str:
    ir, symbols = analyzed.ir, analyzed.symbols
    names = Names(analyzed)
    writer = ExprWriter(analyzed, names, names.symbol)
    needs_product = any(
        p.default is not None and len(p.index_sets) > 1 for p in symbols.params.values()
    )

    body: list[str] = ["inf = solver.infinity()", "", "# Decision variables"]
    for v in ir.variables:
        info = symbols.vars[v.name]
        local = names.symbol(v.name)
        note = comment_text(v.label + (f" ({v.unit})" if v.unit else ""))
        if not info.index_sets:
            line = f"{local} = {_new_var(info, py_str(v.name))}"
        else:
            sets = [names.symbol(s) for s in info.index_sets]
            keys = sets[0] if len(sets) == 1 else f"product({', '.join(sets)})"
            needs_product = needs_product or len(sets) > 1
            make = _new_var(info, f"label({py_str(v.name)}, key)")
            line = f"{local} = {{key: {make} for key in {keys}}}"
        if note and len(line) + len(note) + 8 <= WIDTH:
            body.append(f"{line}  # {note}")
        else:
            body += [f"# {note}"] if note else []
            body.append(line)

    goal = ir.objective.sense.capitalize()
    unit = f" ({ir.objective.unit})" if ir.objective.unit else ""
    body += ["", f"# {goal} {comment_text(ir.objective.name + unit)}"]
    body += call(f"solver.{goal}", [Arg(writer.terms(analyzed.objective, {}))], 4)

    for pc in analyzed.constraints:
        con = ir.constraint_by_id(pc.id)
        assert con is not None
        about = con.name + (f": {con.explanation}" if con.explanation else "")
        skipped = constant_keys(analyzed, pc.id)
        body.append("")
        body += comment_lines(about, WIDTH - 4)
        if not pc.bindings and skipped:
            body.append("# (No variables are left in this constraint; it always holds.)")
            continue
        scope = {b.index: b.set_name for b in pc.bindings}
        args = [names.index(b.index) for b in pc.bindings]
        depth = 0
        for b in pc.bindings:
            loop = f"for {names.index(b.index)} in {names.symbol(b.set_name)}:"
            body.append("    " * depth + loop)
            depth += 1
        pad = "    " * depth
        if skipped:
            body.append(f"{pad}if {skip_test(skipped, args)}:  # no variables left: always holds")
            body.append(f"{pad}    continue")
        if not args:
            row_name = py_str(pc.id)
        elif len(args) == 1:
            row_name = f"label({py_str(pc.id)}, {args[0]})"
        else:
            row_name = f"label({py_str(pc.id)}, ({', '.join(args)}))"
        relation = writer.relation(pc.lhs, con.sense, pc.rhs, scope)
        add = call("solver.Add", [Arg(relation), Arg([row_name])], 4 + len(pad))
        body += indent(add, len(pad))

    variables = [f"{py_str(v.name)}: {names.symbol(v.name)}" for v in ir.variables]
    body += ["", *returned_dict(variables, 4)]

    file = filename(analyzed)
    lines = [
        *pycode.header(analyzed, "an OR-Tools linear solver model", "ortools", file),
        "",
        "import argparse",
        "import json",
    ]
    if needs_product:
        lines.append("from itertools import product")
    lines += [
        "",
        "from ortools.linear_solver import pywraplp",
        "",
        f"MODEL_NAME = {py_str(ir.name)}",
        f"OBJECTIVE_NAME = {py_str(ir.objective.name)}",
        f"DEFAULT_SOLVER = {py_str(default_solver(analyzed))}"
        "  # GLOP or PDLP for LPs; SCIP, CBC or CP-SAT for integer models",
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
        "def build_model(solver):",
        '    """Add the variables, objective and constraints to `solver`; return the variables."""',
        *indent(body, 4),
        "",
        "",
        pycode.section("solve"),
        "",
        *_SOLVE.strip("\n").splitlines(),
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
    pywraplp.Solver.OPTIMAL: "optimal",
    pywraplp.Solver.FEASIBLE: "feasible",
    pywraplp.Solver.INFEASIBLE: "infeasible",
    pywraplp.Solver.UNBOUNDED: "unbounded",
    pywraplp.Solver.NOT_SOLVED: "time_limit",
}


def solve(backend=DEFAULT_SOLVER, time_limit=60.0):
    """Solve and return the status, the objective value and every variable's value."""
    solver = pywraplp.Solver.CreateSolver(backend)
    if solver is None:
        raise SystemExit(f"This OR-Tools build has no {backend!r} solver.")
    decisions = build_model(solver)
    solver.SetTimeLimit(int(time_limit * 1000))
    params = pywraplp.MPSolverParameters()
    if solver.IsMip():
        params.SetDoubleParam(params.RELATIVE_MIP_GAP, 1e-6)
    status = STATUS.get(solver.Solve(params), "error")
    if status in ("infeasible", "unbounded", "error"):
        status = settle(solver, status)
    result = {"status": status, "solver": backend, "objective": None, "values": None}
    if status in ("optimal", "feasible"):
        result["objective"] = solver.Objective().Value()
        result["values"] = {
            label(name, index): var.solution_value()
            for name, table in decisions.items()
            for index, var in entries(table)
        }
    return result


def settle(solver, status):
    """GLOP reports an unbounded LP as infeasible and CP-SAT gives up on one. Solving again
    without the objective decides: if any point satisfies the constraints, it is unbounded."""
    solver.Objective().Clear()
    code = solver.Solve()
    if code in (pywraplp.Solver.OPTIMAL, pywraplp.Solver.FEASIBLE):
        return "unbounded"
    if code == pywraplp.Solver.INFEASIBLE:
        return "infeasible"
    return status


def entries(table):
    """(index, variable) pairs of an indexed variable; (None, variable) for a scalar one."""
    return table.items() if isinstance(table, dict) else [(None, table)]
'''

_MAIN = """
def main():
    parser = argparse.ArgumentParser(description=f"Solve the model {MODEL_NAME!r} with OR-Tools.")
    parser.add_argument("--json", action="store_true", help="print the result as JSON")
    parser.add_argument("--solver", default=DEFAULT_SOLVER, help=f"default {DEFAULT_SOLVER}")
    parser.add_argument("--time-limit", type=float, default=60.0, help="seconds (default 60)")
    args = parser.parse_args()
    result = solve(args.solver, args.time_limit)
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        report(result)


if __name__ == "__main__":
    main()
"""
