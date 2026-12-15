"""Exported Python scripts.

Two promises are checked here. The scripts are safe text: whatever the model's labels contain,
it ends up in a string literal or a one-line comment, never in code. And each script runs on
its own (in a separate interpreter, isolated from this project) and reproduces the app's result.
"""

from __future__ import annotations

import ast
import io
import json
import math
import subprocess
import sys
import tokenize
import unicodedata
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.benchmarks.registry import get_problem, load_problems
from app.config import get_settings
from app.export import ExportedScript, export_scripts
from app.export.pycode import comment_text, py_number, py_str, slug
from app.ir.compiler import CompiledModel, sense_holds
from app.main import create_app
from app.pipeline import solve_model
from tests.conftest import analyzed, minimal_ir, ready_ir

RUN_TIMEOUT_S = 120
ALLOWED_IMPORTS = {"argparse", "json", "itertools", "pyomo.environ", "ortools.linear_solver"}


def stress_ir() -> dict[str, Any]:
    """Lags, literal and numeric indices, names that clash with the script's own helpers, with
    Python builtins (open, type) or with Pyomo model attributes (index, load), a row with no
    variables, defaults, free and signed variables, and awkward text."""
    return {
        "name": 'Plan 🚀 / Q1 "stress" test',
        "summary": 'Line one\nline two  after a separator ‮ reversed """',
        "assumptions": ["Quotes \" and ' and a backslash \\ are harmless", "x\r\nimport os"],
        "sets": [
            {"name": "index", "label": "Periods", "elements": ["Jan", "Feb", "Mar"]},
            {
                "name": "Sites",
                "label": "Sites\nnewline",
                "elements": ["New York", "2024", "O'Hare"],
            },
            {"name": "entries", "label": "Clashes with a helper", "elements": ["a", "b"]},
        ],
        "parameters": [
            {
                "name": "type",
                "label": "Demand",
                "unit": "units",
                "index_sets": ["index"],
                "entries": [
                    {"key": ["Jan"], "value": 10},
                    {"key": ["Feb"], "value": 20},
                    {"key": ["Mar"], "value": 15},
                ],
            },
            {"name": "label", "label": "Capacity per period", "unit": "units", "value": 18},
            {"name": "shift", "label": "Holding cost", "unit": "$/unit", "value": 0.5},
            {
                "name": "key",
                "label": "Site cost\n# not a comment",
                "unit": "$/unit",
                "index_sets": ["Sites", "entries"],
                "entries": [{"key": ["New York", "a"], "value": 3}],
                "default": 1.25,
            },
            {"name": "product", "label": "Bonus", "value": 2},
        ],
        "variables": [
            {
                "name": "make",
                "label": "Production",
                "unit": "units",
                "index_sets": ["index"],
                "domain": "integer",
            },
            {"name": "load", "label": "Inventory", "unit": "units", "index_sets": ["index"]},
            {
                "name": "at",
                "label": "Site use",
                "unit": "units",
                "index_sets": ["Sites", "entries"],
                "upper_bound": 4,
            },
            {"name": "open", "label": "Open flag", "domain": "binary"},
            {"name": "free", "label": "Free variable", "lower_bound": None, "upper_bound": 5},
            {
                "name": "neg",
                "label": "Signed integer",
                "domain": "integer",
                "lower_bound": -5,
                "upper_bound": 5,
            },
        ],
        "objective": {
            "sense": "minimize",
            "name": "Total cost",
            "unit": "$",
            "expression": "sum(m in index: 2*make[m] + shift*load[m]) "
            "+ sum(s in Sites, e in entries: key[s,e]*at[s,e]) + 7*open + free/2 "
            "- product*neg + 3",
        },
        "constraints": [
            {
                "id": "balance",
                "name": "Balance",
                "forall": "m in index",
                "lhs": "load[m-1] + make[m] - load[m]",
                "sense": "==",
                "rhs": "type[m]",
                "explanation": "Stock carried in\nplus production meets demand.",
            },
            {
                "id": "shift_cap",
                "name": "Capacity",
                "forall": "m in index",
                "lhs": "make[m]",
                "sense": "<=",
                "rhs": "label",
            },
            {
                "id": "name",
                "name": "Site total",
                "lhs": "sum(s in Sites, e in entries: at[s,e])",
                "sense": ">=",
                "rhs": "3",
            },
            {
                "id": "main",
                "name": "Literal elements",
                "lhs": 'at[\'New York\', a] + at[2024, "b"] + at["O\'Hare", a]',
                "sense": ">=",
                "rhs": "1",
            },
            {
                "id": "carry",
                "name": "Carry cap",
                "forall": "m in index",
                "lhs": "load[m-1]",  # no variables at all in January
                "sense": "<=",
                "rhs": "100",
            },
            {"id": "free_floor", "name": "Free floor", "lhs": "free", "sense": ">=", "rhs": "-3"},
            {
                "id": "neg_link",
                "name": "Signed link",
                "lhs": "-(neg + 2)",
                "sense": "<=",
                "rhs": "2*(open - 1) + 10/2",
            },
            {"id": "flag_need", "name": "Flag", "lhs": "open", "sense": ">=", "rhs": "0.5"},
            {
                "id": "long_row",
                "name": "A long row",
                "lhs": "make['Jan'] + make['Feb'] + make['Mar'] + load['Jan'] + load['Feb'] "
                "+ load['Mar'] + at['New York', a] + at['New York', b] + at[2024, a] "
                "+ at[2024, b] + open + free + neg",
                "sense": "<=",
                "rhs": "1000",
            },
        ],
    }


HOSTILE = "x\n__import__('os').system('echo pwned')\r\n  ‮⁦\x0b\x0c\x1c\x85 \"\"\" ''' \\ # \x00 end"


def hostile_ir() -> dict[str, Any]:
    """Every free-text field filled with an attempt to break out of a comment or string."""
    ir = minimal_ir(name=HOSTILE, summary=HOSTILE, assumptions=[HOSTILE])
    ir["sets"] = [{"name": "S", "label": HOSTILE, "elements": [HOSTILE, "b"]}]
    ir["parameters"][0].update(label=HOSTILE, unit=HOSTILE)
    ir["parameters"].append(
        {
            "name": "weight",
            "label": HOSTILE,
            "index_sets": ["S"],
            "entries": [{"key": [HOSTILE], "value": 1}, {"key": ["b"], "value": 2}],
        }
    )
    ir["variables"][0].update(label=HOSTILE, unit=HOSTILE)
    ir["objective"].update(name=HOSTILE, unit=HOSTILE)
    ir["constraints"][0].update(name=HOSTILE, explanation=HOSTILE)
    return ir


# ----------------------------------------------------------------------------- running


@dataclass(frozen=True)
class Case:
    model: str  # benchmark id, "stress" or "hostile"
    target: str
    solver: str = ""  # --solver for the OR-Tools script; "" runs its default

    @property
    def id(self) -> str:
        return "-".join(part for part in (self.model, self.target, self.solver) if part)


@dataclass(frozen=True)
class Run:
    returncode: int
    stdout: str
    stderr: str


def model_ir(model: str) -> dict[str, Any]:
    if model == "stress":
        return stress_ir()
    if model == "hostile":
        return hostile_ir()
    return ready_ir(get_problem(model))


def _cases() -> list[Case]:
    cases = []
    for model in [*(p.id for p in load_problems()), "stress", "hostile"]:
        cases += [Case(model, "pyomo"), Case(model, "ortools")]
        if analyzed(model_ir(model)).compiled.problem_class in ("IP", "BIP"):
            cases.append(Case(model, "ortools", "CP-SAT"))
    return cases


CASES = _cases()


def scripts_for(model: str) -> dict[str, ExportedScript]:
    return {s.target: s for s in export_scripts(analyzed(model_ir(model)))}


def _run(path: Path, solver: str) -> Run:
    args = [sys.executable, "-I", str(path), "--json"]  # -I: nothing from this project leaks in
    if solver:
        args += ["--solver", solver]
    proc = subprocess.run(
        args, capture_output=True, text=True, timeout=RUN_TIMEOUT_S, cwd=path.parent, check=False
    )
    return Run(proc.returncode, proc.stdout, proc.stderr)


@pytest.fixture(scope="module")
def runs(tmp_path_factory: pytest.TempPathFactory) -> Iterator[dict[Case, Run]]:
    """Every script run once, in parallel, each in its own interpreter."""
    folder = tmp_path_factory.mktemp("exports")
    jobs: dict[Case, tuple[Path, str]] = {}
    for case in CASES:
        script = scripts_for(case.model)[case.target]
        path = folder / f"{case.model}_{script.filename}"
        path.write_text(script.code, encoding="utf-8")
        jobs[case] = (path, case.solver)
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = {case: pool.submit(_run, *job) for case, job in jobs.items()}
        yield {case: future.result() for case, future in futures.items()}


def check_plan(compiled: CompiledModel, result: dict[str, Any]) -> None:
    """The script's plan satisfies every row of the app's own model and has its objective."""
    values = [result["values"][v.label] for v in compiled.variables]
    for row in compiled.rows:
        activity = row.activity(values)
        assert sense_holds(activity, row.sense, row.rhs, 1e-6 * max(1.0, abs(row.rhs))), row.label
    assert math.isclose(compiled.objective_value(values), result["objective"], abs_tol=1e-6)


@pytest.mark.slow
@pytest.mark.parametrize("case", CASES, ids=[c.id for c in CASES])
def test_exported_script_reproduces_the_app(case: Case, runs: dict[Case, Run]) -> None:
    run = runs[case]
    assert run.returncode == 0, run.stderr[-2000:]
    result = json.loads(run.stdout)  # stdout carries the JSON and nothing else
    ir = model_ir(case.model)
    app = solve_model(ir).solution
    assert app is not None
    assert result["status"] == app.status
    if app.objective is None:
        assert result["objective"] is None and result["values"] is None
        return
    assert math.isclose(result["objective"], app.objective, rel_tol=1e-6, abs_tol=1e-6)
    check_plan(analyzed(ir).compiled, result)
    if case.model in {p.id for p in load_problems()}:
        expected = get_problem(case.model).expected
        assert result["status"] == expected.status
        assert expected.objective is None or math.isclose(
            result["objective"], expected.objective, rel_tol=1e-6
        )


# ----------------------------------------------------------------------------- safety

_INVISIBLE = {"Cc", "Cf", "Zl", "Zp", "Co", "Cs", "Cn"}


@pytest.mark.parametrize("target", ["pyomo", "ortools"])
def test_hostile_text_stays_inside_strings_and_comments(target: str) -> None:
    code = scripts_for("hostile")[target].code
    compile(code, "<export>", "exec")
    tokens = list(tokenize.generate_tokens(io.StringIO(code).readline))
    names = {t.string for t in tokens if t.type == tokenize.NAME}
    assert not names & {"__import__", "os", "system", "eval", "exec", "subprocess", "open"}
    for token in tokens:
        if token.type == tokenize.COMMENT:
            assert not {unicodedata.category(ch) for ch in token.string} & _INVISIBLE, token
    # No raw line breaks of any kind, NUL or bidi controls anywhere in the file.
    assert not set(code) & set("\r\x0b\x0c\x1c\x1d\x1e\x85  ‮⁦\x00")

    tree = ast.parse(code)
    imported = {
        alias.name if isinstance(node, ast.Import) else node.module
        for node in ast.walk(tree)
        if isinstance(node, ast.Import | ast.ImportFrom)
        for alias in node.names
    }
    assert imported <= ALLOWED_IMPORTS
    constants = {
        node.targets[0].id: ast.literal_eval(node.value)
        for node in tree.body
        if isinstance(node, ast.Assign)
        and isinstance(node.targets[0], ast.Name)
        and node.targets[0].id in {"MODEL_NAME", "OBJECTIVE_NAME", "S", "weight"}
    }
    stripped = HOSTILE.strip()  # the IR trims surrounding whitespace
    assert constants == {
        "MODEL_NAME": stripped,
        "OBJECTIVE_NAME": stripped,
        "S": [stripped, "b"],
        "weight": {stripped: 1, "b": 2},
    }


@pytest.mark.parametrize(
    "text",
    ["plain", 'say "hi"', "it's", "both ' and \"", "back\\slash", "line\nbreak", HOSTILE, "🚀"],
)
def test_string_literals_round_trip(text: str) -> None:
    literal = py_str(text)
    assert ast.literal_eval(literal) == text
    assert "\n" not in literal and " " not in literal and "‮" not in literal
    if '"' not in text:
        assert literal.startswith('"')


def test_comment_text_is_one_visible_line() -> None:
    flat = comment_text(HOSTILE)
    assert "\n" not in flat and "\r" not in flat
    assert not {unicodedata.category(ch) for ch in flat} & _INVISIBLE
    assert flat.startswith("x __import__")
    assert comment_text("a" * 500, limit=10) == "aaaaaaaaa…"


def test_numbers_and_file_names() -> None:
    assert [py_number(v) for v in (40.0, 2.5, 1e-06, -3.0, -0.0, 1e20)] == [
        "40",
        "2.5",
        "1e-06",
        "-3",
        "0",
        "1e+20",
    ]
    assert py_number(math.inf) == 'float("inf")'
    assert slug('Plan 🚀 / Q1 "stress" test') == "plan_q1_stress_test"
    assert slug("Café crème") == "cafe_creme"
    assert slug("🚀") == "model"


# ----------------------------------------------------------------------------- shape


def test_names_that_clash_with_the_script_are_renamed() -> None:
    scripts = scripts_for("stress")
    pyomo, ortools = scripts["pyomo"].code, scripts["ortools"].code
    for code in (pyomo, ortools):
        assert "label_ = 18" in code and "shift_ = 0.5" in code
        assert code.count("\ndef label(") == 1 and code.count("\ndef shift(") == 1
    assert "m.at_ = pyo.Var(m.Sites, m.entries_" in pyomo
    assert "def main_" not in pyomo and "m.main_ = pyo.Constraint(" in pyomo
    assert "m.name_con = pyo.Constraint(" in pyomo  # 'name' is an attribute of every Pyomo model
    # The results still use the model's own names.
    assert '"at": at_' in ortools and "{'at': m.at_" not in pyomo and '"at": m.at_' in pyomo


def test_builtins_and_pyomo_attributes_are_renamed_where_they_matter() -> None:
    scripts = scripts_for("stress")
    pyomo, ortools = scripts["pyomo"].code, scripts["ortools"].code
    for code in (pyomo, ortools):  # Python builtins and the model variable m: never shadowed
        assert "type_ = {" in code and "open_" in code and "for m_ in index" in code
    # index and load are attributes of every Pyomo model, so only the Pyomo script renames them.
    assert "m.index_ = pyo.Set(initialize=index_)" in pyomo
    assert "m.load_ = pyo.Var(m.index_, domain=pyo.NonNegativeReals)" in pyomo
    assert "def balance(m, m_):" in pyomo and '"load": m.load_' in pyomo
    assert 'index = ["Jan", "Feb", "Mar"]' in ortools
    assert 'load = {key: solver.NumVar(0, inf, label("load", key)) for key in index}' in ortools


def test_rows_without_variables_are_left_out() -> None:
    scripts = scripts_for("stress")
    assert 'if m_ in {"Jan"}:  # no variables left: always holds' in scripts["pyomo"].code
    assert "return pyo.Constraint.Skip" in scripts["pyomo"].code
    assert 'if m_ in {"Jan"}:' in scripts["ortools"].code


def test_scripts_follow_the_formulation() -> None:
    scripts = scripts_for("product_mix")
    pyomo = scripts["pyomo"]
    assert pyomo.filename == "factory_product_mix_pyomo.py"
    assert pyomo.requires == "pyomo highspy"
    assert "labor_hours = 160  # Available labor (hours)" in pyomo.code
    assert "m.x = pyo.Var(domain=pyo.NonNegativeIntegers)  # Product A (units)" in pyomo.code
    assert "m.labor = pyo.Constraint(expr=labor_a*m.x + labor_b*m.y <= labor_hours)" in pyomo.code
    ortools = scripts["ortools"]
    assert ortools.filename == "factory_product_mix_ortools.py"
    assert 'DEFAULT_SOLVER = "SCIP"' in ortools.code
    assert 'solver.Add(labor_a*x + labor_b*y <= labor_hours, "labor")' in ortools.code
    lp = scripts_for("transportation")["ortools"].code
    assert 'DEFAULT_SOLVER = "GLOP"' in lp
    assert "for i in Plants:\n        solver.Add(sum(ship[i, j] for j in Markets)" in lp
    assert "from itertools import product" in lp  # ship is indexed by two sets


def test_every_line_is_reasonably_short() -> None:
    for model in ("product_mix", "transportation", "stress"):
        for script in scripts_for(model).values():
            long = [line for line in script.code.splitlines() if len(line) > 100]
            assert not long, (script.filename, long)


# ----------------------------------------------------------------------------- API


@pytest.fixture
def client() -> Iterator[TestClient]:
    get_settings.cache_clear()
    with TestClient(create_app()) as c:
        yield c


def test_export_endpoint_returns_both_scripts(client: TestClient) -> None:
    ir = get_problem("product_mix").ir
    body = client.post("/api/export", json={"ir": ir}).json()
    assert [s["target"] for s in body["scripts"]] == ["pyomo", "ortools"]
    assert [s["title"] for s in body["scripts"]] == ["Pyomo + HiGHS", "OR-Tools"]
    assert body["ignored_overrides"] == []


def test_export_uses_the_slider_values(client: TestClient) -> None:
    ir = get_problem("product_mix").ir
    body = client.post(
        "/api/export", json={"ir": ir, "overrides": {"param:labor_hours": 200, "nope": 1}}
    ).json()
    pyomo = body["scripts"][0]["code"]
    assert "labor_hours = 200  # Available labor (hours)" in pyomo
    assert body["ignored_overrides"] == ["nope"]


def test_a_model_with_missing_numbers_is_not_exported(client: TestClient) -> None:
    res = client.post("/api/export", json={"ir": get_problem("missing_labor").ir})
    assert res.status_code == 422
    assert res.json()["detail"].startswith("Enter the missing numbers first (Available labor")


def test_an_invalid_model_is_not_exported(client: TestClient) -> None:
    ir = minimal_ir()
    ir["constraints"][0]["lhs"] = "x + z"
    res = client.post("/api/export", json={"ir": ir})
    assert res.status_code == 422
    assert res.json()["detail"].startswith("Fix the model before exporting it: ")
