"""Deterministic validation of an IR before it is solved.

``analyze_ir`` is the single entry point used by the API, the LLM retry loop and
the benchmarks. It returns a :class:`ValidationReport` (structured issues the UI
can display) and, when there are no errors, an :class:`AnalyzedModel` holding the
parsed expressions and the compiled instance model.
"""

from __future__ import annotations

import itertools
import math
import re
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, Field, ValidationError

from app.ir import expr as ast
from app.ir import units
from app.ir.compiler import CompiledModel, CompileError, ParsedConstraint, compile_model
from app.ir.issues import Issue, error, info, warning
from app.ir.schema import ModelIR
from app.ir.semantics import (
    MAX_PARAM_KEYS,
    ExprInfo,
    SymbolTable,
    build_symbol_table,
    check_bindings,
    check_expression,
)


@dataclass(frozen=True)
class Limits:
    max_variables: int = 5000
    max_constraints: int = 5000
    max_set_size: int = 2000


class ModelStats(BaseModel):
    variables: int
    constraints: int
    integer_variables: int
    binary_variables: int
    nonzeros: int
    problem_class: str  # LP | MILP | IP | BIP


# Codes for numbers the model needs but does not have. NEEDS_INPUT: the formulation flagged the
# value in missing_info (an expected question for the user). PARAM_MISSING_VALUE: it did not.
MISSING_VALUE_CODES = frozenset({"NEEDS_INPUT", "PARAM_MISSING_VALUE"})
# More missing entries than this are not asked one by one; they stay a plain error.
MAX_INPUT_FIELDS = 24


class NeededInput(BaseModel):
    """A number the description did not give. The user provides it before the model is solved."""

    param: str
    key: list[str] = Field(default_factory=list)  # entry key for an indexed parameter
    label: str  # "Available labor", or "Demand (Chicago)" for one entry
    unit: str | None = None
    question: str
    flagged: bool  # the formulation listed it in missing_info


class ValidationReport(BaseModel):
    ok: bool
    issues: list[Issue]
    stats: ModelStats | None = None
    needs_input: list[NeededInput] = Field(default_factory=list)

    @property
    def errors(self) -> list[Issue]:
        return [i for i in self.issues if i.severity == "error"]

    @property
    def blocking_errors(self) -> list[Issue]:
        """Errors other than flagged missing values (those are questions, not mistakes)."""
        return [i for i in self.errors if i.code != "NEEDS_INPUT"]


@dataclass
class ParsedModel:
    """Parsed and checked expressions: enough to render LaTeX, not necessarily to solve."""

    ir: ModelIR
    symbols: SymbolTable
    objective: ast.Node
    constraints: list[ParsedConstraint]


@dataclass
class AnalyzedModel(ParsedModel):
    compiled: CompiledModel
    issues: list[Issue] = field(default_factory=list)


def pydantic_issues(exc: ValidationError) -> list[Issue]:
    issues = []
    for err in exc.errors():
        loc = [str(p) for p in err["loc"]]
        path = "/" + "/".join(loc) if loc else ""
        where = ".".join(loc) or "model"
        issues.append(error("SCHEMA", f"{where}: {err['msg']}", path))
    return issues


@dataclass
class _Checked:
    """Result of the checking half of :func:`analyze_ir` (before compilation)."""

    issues: list[Issue]
    symbols: SymbolTable
    objective: ast.Node | None
    constraints: list[ParsedConstraint]
    infos: dict[str, ExprInfo]
    needs_input: list[NeededInput]
    complete: bool  # every expression parsed and checked


def analyze_ir(
    raw: ModelIR | dict[str, Any] | object,
    *,
    source_text: str | None = None,
    limits: Limits | None = None,
) -> tuple[ValidationReport, AnalyzedModel | None]:
    limits = limits or Limits()
    if isinstance(raw, ModelIR):
        ir = raw
    else:
        if not isinstance(raw, dict):
            return ValidationReport(
                ok=False, issues=[error("SCHEMA", "The model must be a JSON object.")]
            ), None
        try:
            ir = ModelIR.model_validate(raw)
        except ValidationError as exc:
            return ValidationReport(ok=False, issues=pydantic_issues(exc)), None

    checked = _check(ir, limits)
    issues, symbols, objective = checked.issues, checked.symbols, checked.objective
    parsed, infos = checked.constraints, checked.infos
    if any(i.severity == "error" for i in issues) or objective is None:
        return ValidationReport(ok=False, issues=issues, needs_input=checked.needs_input), None

    n_var_instances = sum(_count(symbols, v.index_sets) for v in symbols.vars.values())
    n_row_instances = sum(_count(symbols, [b.set_name for b in pc.bindings]) for pc in parsed)
    if n_var_instances > limits.max_variables:
        issues.append(
            error(
                "SIZE_LIMIT",
                f"The model has {n_var_instances} variables (limit {limits.max_variables}).",
                "/variables",
            )
        )
    if n_row_instances > limits.max_constraints:
        issues.append(
            error(
                "SIZE_LIMIT",
                f"The model has {n_row_instances} constraints (limit {limits.max_constraints}).",
                "/constraints",
            )
        )
    if any(i.severity == "error" for i in issues):
        return ValidationReport(ok=False, issues=issues), None

    try:
        compiled = compile_model(ir, symbols, objective, parsed)
    except CompileError as exc:
        issues.append(error("EVALUATION", str(exc)))
        return ValidationReport(ok=False, issues=issues), None

    _check_constant_rows(ir, compiled, issues)
    _check_usage(ir, symbols, infos, issues)
    _check_unbounded(compiled, issues)
    _check_units(ir, symbols, objective, parsed, issues)
    if source_text:
        _check_sources(ir, source_text, issues)

    stats = ModelStats(
        variables=len(compiled.variables),
        constraints=len(compiled.rows),
        integer_variables=sum(1 for v in compiled.variables if v.domain == "integer"),
        binary_variables=sum(1 for v in compiled.variables if v.domain == "binary"),
        nonzeros=sum(len(r.coefs) for r in compiled.rows),
        problem_class=compiled.problem_class,
    )
    ok = not any(i.severity == "error" for i in issues)
    report = ValidationReport(ok=ok, issues=issues, stats=stats)
    if not ok:
        return report, None
    return report, AnalyzedModel(ir, symbols, objective, parsed, compiled, issues)


def _check(ir: ModelIR, limits: Limits) -> _Checked:
    """Symbols, parsing, type and linearity checks, missing values. Never compiles."""
    issues: list[Issue] = []
    symbols = build_symbol_table(ir, issues)
    complete = True
    for i, s in enumerate(ir.sets):
        if len(s.elements) > limits.max_set_size:
            issues.append(
                error(
                    "SIZE_LIMIT",
                    f"Set '{s.name}' has {len(s.elements)} elements (limit {limits.max_set_size}).",
                    f"/sets/{i}",
                )
            )

    infos: dict[str, ExprInfo] = {}
    objective = _parse(ir.objective.expression, "/objective/expression", issues)
    if objective is not None:
        obj_info = check_expression(objective, {}, symbols, "/objective/expression", issues)
        infos["__objective__"] = obj_info
        if obj_info.ok and obj_info.degree == 0:
            issues.append(
                warning(
                    "CONSTANT_OBJECTIVE",
                    "The objective contains no decision variables, so every feasible solution is optimal.",
                    "/objective/expression",
                )
            )

    if not ir.constraints:
        issues.append(warning("NO_CONSTRAINTS", "The model has no constraints.", "/constraints"))
    if not ir.variables:
        issues.append(error("NO_VARIABLES", "The model has no decision variables.", "/variables"))

    parsed: list[ParsedConstraint] = []
    seen_ids: set[str] = set()
    for i, con in enumerate(ir.constraints):
        base = f"/constraints/{i}"
        if con.id in seen_ids:
            issues.append(
                error("DUPLICATE_NAME", f"Constraint id '{con.id}' is used twice.", f"{base}/id")
            )
        seen_ids.add(con.id)
        bindings: list[ast.Binding] = []
        scope: dict[str, str] | None = {}
        if con.forall:
            try:
                bindings = ast.parse_bindings(con.forall)
            except ast.ExprSyntaxError as exc:
                issues.append(
                    error(
                        "PARSE_ERROR", exc.message, f"{base}/forall", start=exc.start, end=exc.end
                    )
                )
                scope = None
            else:
                scope = check_bindings(bindings, symbols, f"{base}/forall", issues)
        lhs = _parse(con.lhs, f"{base}/lhs", issues)
        rhs = _parse(con.rhs, f"{base}/rhs", issues)
        if lhs is None or rhs is None or scope is None:
            complete = False
            continue
        lhs_info = check_expression(lhs, scope, symbols, f"{base}/lhs", issues)
        rhs_info = check_expression(rhs, scope, symbols, f"{base}/rhs", issues)
        combined = ExprInfo()
        combined.merge(lhs_info)
        combined.merge(rhs_info)
        combined.degree = max(lhs_info.degree, rhs_info.degree)
        infos[con.id] = combined
        if combined.ok and not combined.variables:
            issues.append(
                error(
                    "CONSTANT_CONSTRAINT",
                    f"Constraint '{con.name}' contains no decision variables.",
                    f"{base}/lhs",
                    hint="Every constraint must restrict at least one variable.",
                )
            )
        for b in bindings:
            if b.index not in combined.indices:
                issues.append(
                    warning(
                        "UNUSED_INDEX",
                        f"forall over '{b.index}' never uses '{b.index}', so the same constraint is repeated for every "
                        f"element of {b.set_name}.",
                        f"{base}/forall",
                        start=b.start,
                        end=b.end,
                    )
                )
        parsed.append(ParsedConstraint(con.id, bindings, lhs, rhs))

    _check_missing_info(ir, symbols, issues)
    needs_input = _needed_inputs(ir, symbols)
    _flag_needed_inputs(ir, needs_input, issues)
    return _Checked(
        issues, symbols, objective, parsed, infos, needs_input, complete and objective is not None
    )


def preview_model(ir: ModelIR) -> ParsedModel | None:
    """The parsed model when the only errors are missing values (for a LaTeX preview)."""
    checked = _check(ir, Limits())
    if not checked.complete or checked.objective is None:
        return None
    if any(i.severity == "error" and i.code not in MISSING_VALUE_CODES for i in checked.issues):
        return None
    return ParsedModel(ir, checked.symbols, checked.objective, checked.constraints)


# --------------------------------------------------------------------------- helpers


def _parse(source: str, path: str, issues: list[Issue]) -> ast.Node | None:
    try:
        return ast.parse_expression(source)
    except ast.ExprSyntaxError as exc:
        issues.append(error("PARSE_ERROR", exc.message, path, start=exc.start, end=exc.end))
        return None


def _count(symbols: SymbolTable, set_names: list[str] | tuple[str, ...]) -> int:
    return math.prod(len(symbols.sets[s].elements) for s in set_names) if set_names else 1


def _default_question(label: str, unit: str | None) -> str:
    return f"What is the {label[:1].lower() + label[1:]}" + (f" (in {unit})?" if unit else "?")


def _needed_inputs(ir: ModelIR, symbols: SymbolTable) -> list[NeededInput]:
    """Every parameter value the model needs but does not have, with the question to ask."""
    questions: dict[tuple[str, tuple[str, ...]], str] = {}
    for item in ir.missing_info:
        questions.setdefault((item.param, tuple(item.key)), item.question)
    needed: list[NeededInput] = []
    for param in symbols.params.values():
        keys: list[tuple[str, ...]] = []
        if not param.index_sets:
            keys = [()] if param.scalar is None else []
        elif param.default is None and all(s in symbols.sets for s in param.index_sets):
            if _count(symbols, param.index_sets) <= MAX_PARAM_KEYS:
                keys = [k for k in symbols.keys(param.index_sets) if k not in param.data]
            if len(keys) > MAX_INPUT_FIELDS:
                keys = []  # too many to ask one by one: stays a PARAM_MISSING_VALUE error
        for key in keys:
            question = questions.get((param.name, key)) or questions.get((param.name, ()))
            label = param.label + (f" ({', '.join(key)})" if key else "")
            needed.append(
                NeededInput(
                    param=param.name,
                    key=list(key),
                    label=label,
                    unit=param.unit,
                    question=question or _default_question(label, param.unit),
                    flagged=question is not None,
                )
            )
    return needed


def _flag_needed_inputs(ir: ModelIR, needed: list[NeededInput], issues: list[Issue]) -> None:
    """Values flagged in missing_info are questions for the user, not formulation mistakes."""
    flagged = {n.param for n in needed if n.flagged}
    if not flagged:
        return
    positions: dict[str, int] = {}
    for i, p in enumerate(ir.parameters):
        positions.setdefault(p.name, i)  # the first definition is the one in the symbol table
    issues[:] = [
        i
        for i in issues
        if not (
            i.code == "PARAM_MISSING_VALUE"
            and any(i.path.startswith(f"/parameters/{positions[name]}/") for name in flagged)
        )
    ]
    for name in flagged:
        first = next(n for n in needed if n.param == name and n.flagged)
        issues.append(
            error(
                "NEEDS_INPUT",
                first.question,
                f"/parameters/{positions[name]}",
                hint="The description does not give this number. Enter it to solve.",
            )
        )


def _check_missing_info(ir: ModelIR, symbols: SymbolTable, issues: list[Issue]) -> None:
    for i, item in enumerate(ir.missing_info):
        param = symbols.params.get(item.param)
        path = f"/missing_info/{i}"
        if param is None:
            issues.append(
                error(
                    "MISSING_INFO_REF",
                    f"missing_info refers to unknown parameter '{item.param}'.",
                    f"{path}/param",
                )
            )
            continue
        if item.key and len(item.key) != len(param.index_sets):
            issues.append(
                warning(
                    "MISSING_INFO_REF",
                    f"missing_info key for '{item.param}' has the wrong number of elements.",
                    f"{path}/key",
                )
            )
            continue
        value = param.lookup(tuple(item.key)) if param.index_sets and item.key else param.scalar
        if value is not None:
            shown = param.label + (f" ({', '.join(item.key)})" if item.key else "")
            unit = f" {param.unit}" if param.unit else ""
            issues.append(
                info(
                    "USER_PROVIDED",
                    f"{shown} = {value:g}{unit} is not in the description; it was entered by hand.",
                    path,
                )
            )


def _check_constant_rows(ir: ModelIR, compiled: CompiledModel, issues: list[Issue]) -> None:
    for row in compiled.constant_rows:
        idx = next(i for i, c in enumerate(ir.constraints) if c.id == row.constraint_id)
        if row.satisfied:
            issues.append(
                warning(
                    "TRIVIAL_CONSTRAINT",
                    f"{row.label} has no variables left after expansion and is always satisfied.",
                    f"/constraints/{idx}",
                )
            )
        else:
            issues.append(
                error(
                    "CONSTANT_CONSTRAINT",
                    f"{row.label} has no variables after expansion and can never be satisfied "
                    f"({row.lhs_value:g} {row.sense} 0).",
                    f"/constraints/{idx}",
                )
            )


def _check_usage(
    ir: ModelIR, symbols: SymbolTable, infos: dict[str, ExprInfo], issues: list[Issue]
) -> None:
    in_objective = infos.get("__objective__", ExprInfo()).variables
    in_constraints: set[str] = set()
    used_params: set[str] = set()
    for key, inf in infos.items():
        used_params |= inf.parameters
        if key != "__objective__":
            in_constraints |= inf.variables
    for i, v in enumerate(ir.variables):
        path = f"/variables/{i}"
        if v.name not in in_objective and v.name not in in_constraints:
            issues.append(warning("UNUSED_VARIABLE", f"Variable '{v.name}' is never used.", path))
        elif v.name not in in_constraints:
            info_ = symbols.vars[v.name]
            bounded = info_.lower is not None and info_.upper is not None
            issues.append(
                (info if bounded else warning)(
                    "UNCONSTRAINED_VARIABLE",
                    f"'{v.label}' ({v.name}) appears in no constraint; only its bounds limit it.",
                    path,
                )
            )
    for i, p in enumerate(ir.parameters):
        if p.name not in used_params:
            issues.append(
                info("UNUSED_PARAMETER", f"Parameter '{p.name}' is never used.", f"/parameters/{i}")
            )


def _check_unbounded(compiled: CompiledModel, issues: list[Issue]) -> None:
    """Flag variables that improve the objective while nothing limits them in that direction.

    If the model is feasible this is a proof of unboundedness; we report it as a
    warning before solving and let the solver confirm.
    """
    sign = 1.0 if compiled.sense == "maximize" else -1.0
    limited_up: set[int] = set()
    limited_down: set[int] = set()
    for row in compiled.rows:
        for j, a in row.coefs.items():
            if row.sense == "==":
                limited_up.add(j)
                limited_down.add(j)
            elif (row.sense == "<=") == (a > 0):
                limited_up.add(j)
            else:
                limited_down.add(j)
    flagged: dict[str, list[str]] = {}
    for j, c in compiled.objective.items():
        v = compiled.variables[j]
        improving_up = sign * c > 0
        if improving_up and v.upper is None and j not in limited_up:
            flagged.setdefault(v.name, []).append(v.label + " up")
        elif not improving_up and v.lower is None and j not in limited_down:
            flagged.setdefault(v.name, []).append(v.label + " down")
    for name, items in flagged.items():
        first = items[0].rsplit(" ", 1)
        direction = "Increasing" if first[1] == "up" else "Decreasing"
        more = f" (and {len(items) - 1} more)" if len(items) > 1 else ""
        issues.append(
            warning(
                "LIKELY_UNBOUNDED",
                f"{direction} {first[0]}{more} improves the objective and no constraint or bound stops it, "
                "so the objective is probably unbounded.",
                f"/variables/{_var_position(compiled, name)}",
                hint="Add the missing capacity, demand or budget limit.",
            )
        )


def _var_position(compiled: CompiledModel, name: str) -> int:
    seen: list[str] = []
    for v in compiled.variables:
        if v.name not in seen:
            seen.append(v.name)
    return seen.index(name)


# ----------------------------------------------------------------------------- units


def _additive_terms(node: ast.Node, sign: int = 1) -> list[tuple[int, ast.Node]]:
    if isinstance(node, ast.Paren):
        return _additive_terms(node.inner, sign)
    if isinstance(node, ast.Neg):
        return _additive_terms(node.operand, -sign)
    if isinstance(node, ast.BinOp) and node.op in "+-":
        right_sign = sign if node.op == "+" else -sign
        return _additive_terms(node.left, sign) + _additive_terms(node.right, right_sign)
    return [(sign, node)]


def _term_dim(node: ast.Node, symbols: SymbolTable) -> tuple[units.Dim | None, bool]:
    """(dimension or None if unknown, whether a bare numeric coefficient was involved)."""
    if isinstance(node, ast.Num):
        return None, True
    if isinstance(node, ast.Paren):
        terms = _additive_terms(node.inner)
        dims = [_term_dim(t, symbols) for _, t in terms]
        if any(lit for _, lit in dims):
            return None, True
        known = [d for d, _ in dims if d is not None]
        if len(known) == len(dims) and all(d == known[0] for d in known):
            return known[0], False
        return None, False
    if isinstance(node, ast.Neg):
        return _term_dim(node.operand, symbols)
    if isinstance(node, ast.Sum):
        return _term_dim(ast.Paren(node.body, node.start, node.end), symbols)
    if isinstance(node, ast.BinOp):
        left, lit_l = _term_dim(node.left, symbols)
        right, lit_r = _term_dim(node.right, symbols)
        literal = lit_l or lit_r
        if left is None or right is None:
            return None, literal
        return units.multiply(left, right, 1 if node.op == "*" else -1), literal
    if node.name in symbols.vars:
        return units.parse_unit(symbols.vars[node.name].unit), False
    if node.name in symbols.params:
        return units.parse_unit(symbols.params[node.name].unit), False
    return None, False


def _check_units(
    ir: ModelIR,
    symbols: SymbolTable,
    objective: ast.Node,
    parsed: list[ParsedConstraint],
    issues: list[Issue],
) -> None:
    def source(expr_text: str, node: ast.Node) -> str:
        return expr_text[node.start : node.end].strip()

    for pc in parsed:
        idx = next(i for i, c in enumerate(ir.constraints) if c.id == pc.id)
        con = ir.constraints[idx]
        terms = [(con.lhs, t) for _, t in _additive_terms(pc.lhs)] + [
            (con.rhs, t) for _, t in _additive_terms(pc.rhs)
        ]
        dims = [(text, t, *_term_dim(t, symbols)) for text, t in terms]
        if any(lit for *_, lit in dims):
            continue  # numeric coefficients carry unknown units; stay quiet rather than guess
        known = [(text, t, d) for text, t, d, _ in dims if d is not None]
        for (text_a, a, da), (text_b, b, db) in itertools.pairwise(known):
            if not units.same_dimension(da, db):
                issues.append(
                    warning(
                        "UNIT_MISMATCH",
                        f"In '{con.name}', '{source(text_a, a)}' is measured in {units.describe(da)} but "
                        f"'{source(text_b, b)}' is in {units.describe(db)}.",
                        f"/constraints/{idx}",
                        hint="Check the units of the parameters and variables in this constraint.",
                    )
                )
                break

    obj_dim = units.parse_unit(ir.objective.unit)
    if obj_dim is None:
        return
    for _, term in _additive_terms(objective):
        dim, literal = _term_dim(term, symbols)
        if literal or dim is None:
            continue
        if not units.same_dimension(dim, obj_dim):
            text = ir.objective.expression[term.start : term.end].strip()
            issues.append(
                warning(
                    "UNIT_MISMATCH",
                    f"Objective term '{text}' is in {units.describe(dim)} but the objective is in "
                    f"{units.describe(obj_dim)}.",
                    "/objective/expression",
                    start=term.start,
                    end=term.end,
                )
            )
            break


# ---------------------------------------------------------------------------- sources


def normalize_text(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace("’", "'")).strip().lower()


def _check_sources(ir: ModelIR, source_text: str, issues: list[Issue]) -> None:
    haystack = normalize_text(source_text)
    for i, con in enumerate(ir.constraints):
        if con.source_text and normalize_text(con.source_text) not in haystack:
            issues.append(
                info(
                    "SOURCE_NOT_FOUND",
                    f"The quoted source for '{con.name}' does not appear verbatim in the description.",
                    f"/constraints/{i}/source_text",
                )
            )
    for i, p in enumerate(ir.parameters):
        if p.source_text and normalize_text(p.source_text) not in haystack:
            issues.append(
                info(
                    "SOURCE_NOT_FOUND",
                    f"The quoted source for '{p.label}' does not appear verbatim in the description.",
                    f"/parameters/{i}/source_text",
                )
            )
