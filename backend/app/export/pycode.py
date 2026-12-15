"""Shared pieces of the Python exporters: names, literals, comments and expressions.

The exporters write *text*. Nothing here runs the code it produces, and the server never
executes an exported script. Everything that comes from the model ends up in the script as:

- identifiers, which the IR schema already restricts to ``[A-Za-z_][A-Za-z0-9_]*`` and which
  are renamed here if they would clash with a name the script itself uses, a Python keyword or
  builtin (so a script never shadows, or even mentions, ``open`` or ``eval``), or a dunder name;
- string literals, always written with ``repr``;
- numbers, written from floats;
- ``#`` comments, from which line breaks and invisible control characters are removed.
"""

from __future__ import annotations

import builtins
import keyword
import math
import re
import textwrap
import unicodedata
from collections.abc import Callable, Iterator
from dataclasses import dataclass

from app.ir import expr as ast
from app.ir.validate import AnalyzedModel

# Names the script templates use at module level or inside ``build_model``. An IR name equal to
# one of these is renamed (``label`` -> ``label_``) so it cannot shadow the script's own code.
SCRIPT_NAMES = frozenset(
    {
        # modules and imports
        "argparse", "json", "product", "pyo", "pywraplp",
        # module-level constants and helpers
        "MODEL_NAME", "OBJECTIVE_NAME", "DEFAULT_SOLVER", "STATUS", "build_model", "variables",
        "solve", "settle", "label", "entries", "fmt", "report", "main", "shift", "at",
        # locals of build_model
        "m", "solver", "inf", "key",
        # builtins the scripts call
        "sum", "print", "len", "isinstance", "str", "float", "round", "abs", "int", "dict",
        "tuple", "list", "SystemExit", "None", "True", "False",
    }
)  # fmt: skip

WIDTH = 96  # target line length of the generated code

_BUILTINS = frozenset(dir(builtins))

# Precedence levels for parenthesizing expressions.
_ADD, _MUL, _UNARY, _ATOM = 1, 2, 3, 4


def py_number(value: float) -> str:
    """A Python literal for ``value``: ``40`` rather than ``40.0``, ``2.5``, ``1e-06``."""
    if not math.isfinite(value):
        return f'float("{value}")'
    if value.is_integer() and abs(value) < 1e15:
        return str(int(value))
    return repr(value)


def py_str(text: str) -> str:
    """A string literal, double-quoted where possible.

    ``repr`` escapes backslashes, quotes and every non-printable character (line separators and
    bidi controls included), so the literal is exactly ``text`` and shows as what it is.
    """
    literal = repr(text)
    if literal[0] == "'" and '"' not in text:
        return f'"{literal[1:-1]}"'  # repr chose ' only because text has no quotes at all
    return literal


_LINE_BREAKS = re.compile(r"\s+")


def comment_text(text: str | None, limit: int = 300) -> str:
    """Text that is safe on one ``#`` line.

    Whitespace of every kind (including vertical tabs and Unicode line separators) collapses
    to single spaces, and control and format characters (bidi overrides among them) are
    dropped, so the comment cannot end early or display differently from what it is.
    """
    if not text:
        return ""
    kept = "".join(ch for ch in text if unicodedata.category(ch)[0] != "C" or ch.isspace())
    flat = _LINE_BREAKS.sub(" ", kept).strip()
    return flat if len(flat) <= limit else flat[: limit - 1].rstrip() + "…"


def comment_lines(text: str | None, width: int, limit: int = 600) -> list[str]:
    """``text`` as ``#`` lines wrapped to ``width``."""
    flat = comment_text(text, limit)
    if not flat:
        return []
    wrapped = textwrap.wrap(flat, width - 2, break_long_words=True, break_on_hyphens=False)
    return [f"# {line}" for line in wrapped]


def section(name: str, width: int = 78) -> str:
    """``# ------------- data -------------``"""
    title = f" {name} "
    left = (width - 2 - len(title)) // 2
    return "# " + "-" * left + title + "-" * (width - 2 - len(title) - left)


def slug(name: str, fallback: str = "model") -> str:
    """A file-name-safe stem: ``Factory product mix`` -> ``factory_product_mix``."""
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    stem = re.sub(r"[^a-z0-9]+", "_", ascii_name.lower()).strip("_")[:40].strip("_")
    return stem or fallback


class Names:
    """Python identifiers for the model's names, renamed where they would clash.

    ``avoid`` adds names the target library reserves, such as the attributes of a Pyomo model.
    """

    def __init__(self, analyzed: AnalyzedModel, avoid: frozenset[str] = frozenset()) -> None:
        self._avoid = avoid
        self._taken = set(SCRIPT_NAMES)
        self._symbols: dict[str, str] = {}
        self._indices: dict[str, str] = {}
        symbols = analyzed.symbols
        for name in symbols.all_names():
            self._symbols[name] = self._claim(name)
        for name in sorted(_index_names(analyzed)):
            self._indices[name] = self._claim(name)

    def _claim(self, name: str) -> str:
        safe = name
        while not self._free(safe):
            safe = f"v{safe}" if safe.startswith("__") else f"{safe}_"
        self._taken.add(safe)
        return safe

    def _free(self, name: str) -> bool:
        return not (
            name in self._taken
            or name in self._avoid
            or name in _BUILTINS
            or keyword.iskeyword(name)
            or keyword.issoftkeyword(name)
            or name.startswith("__")
        )

    def symbol(self, name: str) -> str:
        """A set, parameter or variable."""
        return self._symbols[name]

    def index(self, name: str) -> str:
        """A bound index such as ``i`` in ``sum(i in Plants: ...)``."""
        return self._indices[name]

    def fresh(self, name: str) -> str:
        """A new identifier (for a constraint function, say) that clashes with nothing."""
        return self._claim(name)


def _index_names(analyzed: AnalyzedModel) -> set[str]:
    found: set[str] = set()
    for pc in analyzed.constraints:
        found.update(b.index for b in pc.bindings)
        for node in (pc.lhs, pc.rhs):
            found.update(b.index for s in _sums(node) for b in s.bindings)
    found.update(b.index for s in _sums(analyzed.objective) for b in s.bindings)
    return found


def _sums(node: ast.Node) -> Iterator[ast.Sum]:
    if isinstance(node, ast.Sum):
        yield node
        yield from _sums(node.body)
    elif isinstance(node, ast.BinOp):
        yield from _sums(node.left)
        yield from _sums(node.right)
    elif isinstance(node, ast.Neg):
        yield from _sums(node.operand)
    elif isinstance(node, ast.Paren):
        yield from _sums(node.inner)


def uses_lags(analyzed: AnalyzedModel) -> bool:
    nodes = [analyzed.objective, *(n for pc in analyzed.constraints for n in (pc.lhs, pc.rhs))]
    return any(_has_lag(node) for node in nodes)


def _has_lag(node: ast.Node) -> bool:
    if isinstance(node, ast.Ref):
        return any(tok.offset for tok in node.indices or ())
    if isinstance(node, ast.BinOp):
        return _has_lag(node.left) or _has_lag(node.right)
    if isinstance(node, ast.Neg):
        return _has_lag(node.operand)
    if isinstance(node, ast.Paren):
        return _has_lag(node.inner)
    if isinstance(node, ast.Sum):
        return _has_lag(node.body)
    return False


class ExprWriter:
    """Writes an expression AST as Python source.

    ``var_table`` gives the Python expression for a variable (``m.ship`` in Pyomo, ``ship`` in
    OR-Tools); parameters and sets are module-level names. ``scope`` maps each bound index to
    the set it ranges over, exactly as the evaluator resolves them: an unquoted index that is
    bound is a loop variable, anything else is a literal set element.
    """

    def __init__(
        self, analyzed: AnalyzedModel, names: Names, var_table: Callable[[str], str]
    ) -> None:
        self.symbols = analyzed.symbols
        self.names = names
        self.var_table = var_table

    def write(self, node: ast.Node, scope: dict[str, str]) -> str:
        return self._write(node, scope)[0]

    def terms(self, node: ast.Node, scope: dict[str, str]) -> list[str]:
        """The top-level terms of a sum, signs attached: ``['40*m.x', '+ 30*m.y']``."""
        chain: list[tuple[str, ast.Node]] = []
        while isinstance(node, ast.BinOp) and node.op in "+-":
            chain.append((node.op, node.right))
            node = node.left
        parts = [self.write(node, scope)]
        for op, right in reversed(chain):
            text, prec = self._write(right, scope)
            parts.append(f"{op} {text if prec > _ADD else f'({text})'}")
        return parts

    def relation(
        self, lhs: ast.Node, sense: str, rhs: ast.Node, scope: dict[str, str]
    ) -> list[str]:
        """``lhs <= rhs`` as terms for :func:`wrap`: ``['m.x', '+ m.y', '<= cap']``."""
        left = self.terms(lhs, scope)
        right = self.terms(rhs, scope)
        return [*left, f"{sense} {right[0]}", *right[1:]]

    def _write(self, node: ast.Node, scope: dict[str, str]) -> tuple[str, int]:
        if isinstance(node, ast.Num):
            return py_number(node.value), _ATOM
        if isinstance(node, ast.Paren):
            return f"({self.write(node.inner, scope)})", _ATOM
        if isinstance(node, ast.Neg):
            text, prec = self._write(node.operand, scope)
            return f"-{text if prec >= _UNARY else f'({text})'}", _UNARY
        if isinstance(node, ast.BinOp):
            prec = _ADD if node.op in "+-" else _MUL
            left, left_prec = self._write(node.left, scope)
            right, right_prec = self._write(node.right, scope)
            if left_prec < prec:
                left = f"({left})"
            if right_prec < prec or (right_prec == prec and node.op in "-/"):
                right = f"({right})"
            joint = f" {node.op} " if prec == _ADD else node.op
            return f"{left}{joint}{right}", prec
        if isinstance(node, ast.Sum):
            inner = dict(scope)
            loops = []
            for b in node.bindings:
                inner[b.index] = b.set_name
                loops.append(f"for {self.names.index(b.index)} in {self.names.symbol(b.set_name)}")
            return f"sum({self.write(node.body, inner)} {' '.join(loops)})", _ATOM
        return self._ref(node, scope), _ATOM

    def _ref(self, node: ast.Ref, scope: dict[str, str]) -> str:
        is_var = node.name in self.symbols.vars
        table = self.var_table(node.name) if is_var else self.names.symbol(node.name)
        if not node.indices:
            return table
        parts: list[str] = []
        lagged = False
        for tok in node.indices:
            if not tok.quoted and tok.text in scope:
                index = self.names.index(tok.text)
                if tok.offset:
                    lagged = True
                    elements = self.names.symbol(scope[tok.text])
                    parts.append(f"shift({elements}, {index}, {tok.offset})")
                else:
                    parts.append(index)
            else:
                parts.append(py_str(tok.text))
        if lagged:  # zero when the lag runs off the set, as in the solver's model
            return f"at({table}, {', '.join(parts)})"
        return f"{table}[{', '.join(parts)}]"


def wrap(parts: list[str], width: int) -> list[str]:
    """Pack terms onto lines no longer than ``width`` (a term is never split)."""
    lines = [parts[0]]
    for part in parts[1:]:
        if len(lines[-1]) + 1 + len(part) <= width:
            lines[-1] += " " + part
        else:
            lines.append(part)
    return lines


@dataclass(frozen=True)
class Arg:
    """One argument of a generated call: terms that may wrap, after an optional ``expr=``."""

    terms: list[str]
    prefix: str = ""

    @property
    def flat(self) -> str:
        return self.prefix + " ".join(self.terms)


def call(head: str, args: list[Arg], pad: int, width: int = WIDTH) -> list[str]:
    """``head(args)`` laid out like Black would: on one line if it fits, else with the arguments
    on one indented line, else one argument per line with long expressions wrapped.

    ``pad`` is the indentation the lines will get; the returned lines do not include it.
    """
    flat = ", ".join(a.flat for a in args)
    if pad + len(head) + len(flat) + 2 <= width:
        return [f"{head}({flat})"]
    if pad + 4 + len(flat) <= width:
        return [f"{head}(", f"    {flat}", ")"]
    lines = [f"{head}("]
    for arg in args:
        if pad + 4 + len(arg.flat) + 1 <= width:
            lines.append(f"    {arg.flat},")
        elif arg.prefix:
            lines.append(f"    {arg.prefix}(")
            lines += indent(wrap(arg.terms, width - pad - 8), 8)
            lines.append("    ),")
        else:
            wrapped = wrap(arg.terms, width - pad - 4)
            wrapped[-1] += ","
            lines += indent(wrapped, 4)
    lines.append(")")
    return lines


def returned(terms: list[str], pad: int, width: int = WIDTH) -> list[str]:
    """``return <expression>``, wrapped in parentheses when it is too long for one line."""
    line = f"return {' '.join(terms)}"
    if pad + len(line) <= width:
        return [line]
    return ["return (", *indent(wrap(terms, width - pad - 4), 4), ")"]


def returned_dict(entries: list[str], pad: int, width: int = WIDTH) -> list[str]:
    """``return {entries}`` on one line if it fits, else one entry per line."""
    line = f"return {{{', '.join(entries)}}}"
    if pad + len(line) <= width:
        return [line]
    return ["return {", *(f"    {entry}," for entry in entries), "}"]


def indent(lines: list[str], spaces: int) -> list[str]:
    pad = " " * spaces
    return [pad + line if line else line for line in lines]


def key_literal(key: tuple[str, ...]) -> str:
    """The dict key for an indexed value: ``'Seattle'`` or ``('Seattle', 'Chicago')``."""
    if len(key) == 1:
        return py_str(key[0])
    return "(" + ", ".join(py_str(k) for k in key) + ")"


def data_lines(analyzed: AnalyzedModel, names: Names) -> list[str]:
    """Module-level sets and parameters, with labels and units as comments."""
    symbols = analyzed.symbols
    lines: list[str] = []
    for info in symbols.sets.values():
        note = comment_text(info.label)
        if note and note != info.name:
            lines.append(f"# {note}")
        lines.extend(
            _literal_lines(names.symbol(info.name), "[", [py_str(e) for e in info.elements], "]")
        )
    if symbols.sets:
        lines.append("")
    for p in symbols.params.values():
        name = names.symbol(p.name)
        note = comment_text(p.label + (f" ({p.unit})" if p.unit else ""))
        if not p.index_sets:
            assert p.scalar is not None  # an analyzed model has every value
            lines.append(f"{name} = {py_number(p.scalar)}" + (f"  # {note}" if note else ""))
            continue
        if lines and lines[-1]:
            lines.append("")
        if note:
            lines.append(f"# {note}")
        items = [f"{key_literal(k)}: {py_number(v)}" for k, v in p.data.items()]
        lines.extend(_literal_lines(name, "{", items, "}"))
        if p.default is not None:
            sets = [names.symbol(s) for s in p.index_sets]
            keys = sets[0] if len(sets) == 1 else f"product({', '.join(sets)})"
            lines.append(
                f"{name} = {{key: {name}.get(key, {py_number(p.default)}) for key in {keys}}}"
                f"  # keys not listed are {py_number(p.default)}"
            )
    return lines


def _literal_lines(name: str, opening: str, items: list[str], closing: str) -> list[str]:
    """``name = [a, b]`` on one line if it fits, else one item per line."""
    one_line = f"{name} = {opening}{', '.join(items)}{closing}"
    if len(one_line) <= WIDTH:
        return [one_line]
    return [f"{name} = {opening}", *(f"    {item}," for item in items), closing]


LABEL_HELPER = '''
def label(name, index=None):
    """'ship[Seattle, New York]' for one entry of an indexed variable, 'x' for a scalar."""
    if index is None:
        return name
    key = index if isinstance(index, tuple) else (index,)
    return f"{name}[{', '.join(str(k) for k in key)}]"
'''

LAG_HELPERS = '''
def shift(elements, element, offset):
    """The element `offset` places after `element` in an ordered set (before it if negative),
    or None if the set has no such element."""
    position = elements.index(element) + offset
    return elements[position] if 0 <= position < len(elements) else None


def at(table, *key):
    """table[key], or 0 when a lagged index ran off its set (no stock before the first period)."""
    if None in key:
        return 0
    return table[key[0] if len(key) == 1 else key]
'''

FORMAT_HELPERS = '''
def fmt(value):
    """60.0 -> '60', 1234.5678 -> '1,234.5678'."""
    value = round(value, 6) + 0.0
    if value == int(value):
        return f"{int(value):,}"
    return f"{value:,.6f}".rstrip("0").rstrip(".")


def report(result):
    print(f"{MODEL_NAME}: {result['status']} ({result['solver']})")
    if result["objective"] is not None:
        print(f"{OBJECTIVE_NAME} = {fmt(result['objective'])}")
    values = result["values"] or {}
    zeros = 0
    for name, value in values.items():
        if abs(value) < 1e-9:
            zeros += 1
        else:
            print(f"  {name} = {fmt(value)}")
    if zeros:
        print(f"  ({zeros} other variable{'s' if zeros > 1 else ''} at 0)")
'''


def constant_keys(analyzed: AnalyzedModel, constraint_id: str) -> list[tuple[str, ...]]:
    """Keys of the rows of a constraint that have no variables left (they always hold)."""
    return [r.key for r in analyzed.compiled.constant_rows if r.constraint_id == constraint_id]


def skip_test(keys: list[tuple[str, ...]], index_names: list[str]) -> str:
    """``i in {'Topeka'}`` or ``(i, t) in {('A', 'Jan')}`` for the rows to leave out."""
    if len(index_names) == 1:
        members = ", ".join(py_str(k[0]) for k in keys)
        return f"{index_names[0]} in {{{members}}}"
    members = ", ".join(key_literal(k) for k in keys)
    return f"({', '.join(index_names)}) in {{{members}}}"


def header(analyzed: AnalyzedModel, what: str, requires: str, filename: str) -> list[str]:
    ir = analyzed.ir
    lines = [f"# {comment_text(ir.name, 120) or 'Optimization model'}"]
    if ir.summary:
        lines += ["#", *comment_lines(ir.summary, WIDTH)]
    if ir.assumptions:
        lines += ["#", "# Assumptions:"]
        for assumption in ir.assumptions[:8]:
            wrapped = comment_lines(assumption, WIDTH - 4)
            lines += [f"#   - {wrapped[0][2:]}", *(f"#     {w[2:]}" for w in wrapped[1:])]
    lines += [
        "#",
        f"# Exported from Optimum: {what}.",
        f"#   Install:  pip install {requires}",
        f"#   Run:      python {filename}",
        "#             (--json prints a machine-readable result; --help lists the options)",
    ]
    return lines
