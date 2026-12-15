"""IR -> clean LaTeX (KaTeX-compatible).

Scalar parameters are inlined as numbers, so the reference problem reads
``\\max Z = 40x + 30y``; indexed parameters stay symbolic (``c_{i,j}``) and are
explained in a short legend. A scalar the description did not give is drawn as a
boxed symbol until the user enters it. Besides the full ``aligned`` block (for copying),
the renderer returns one row per objective / constraint / domain line so the UI
can render them individually and highlight them on hover.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel

from app.ir import expr as ast
from app.ir.validate import ParsedModel

RowKind = Literal["objective", "constraint", "domain", "legend"]


class LatexRow(BaseModel):
    kind: RowKind
    id: str | None = None
    label: str = ""
    math: str


class LatexOutput(BaseModel):
    document: str
    rows: list[LatexRow]


_TEXT_ESCAPES = {
    "\\": r"\textbackslash{}",
    "&": r"\&",
    "%": r"\%",
    "$": r"\$",
    "#": r"\#",
    "_": r"\_",
    "{": r"\{",
    "}": r"\}",
    "~": r"\textasciitilde{}",
    "^": r"\textasciicircum{}",
}


def text(s: str) -> str:
    return r"\text{" + "".join(_TEXT_ESCAPES.get(ch, ch) for ch in s) + "}"


def fmt_number(value: float) -> str:
    if value == 0:
        return "0"
    if math.isfinite(value) and float(value).is_integer() and abs(value) < 1e15:
        digits = f"{int(value):,}"
        return digits.replace(",", "{,}") if abs(value) >= 10000 else digits.replace(",", "")
    out = f"{value:.6g}"
    if "e" in out:
        mantissa, exp = out.split("e")
        return rf"{mantissa} \times 10^{{{int(exp)}}}"
    return out


def symbol_parts(name: str) -> tuple[str, list[str]]:
    """Base symbol and any subscript implied by the name itself (x1 -> x_1, p_A -> p_A)."""
    m = re.fullmatch(r"([A-Za-z])_?(\d+)", name)
    if m:
        return m.group(1), [m.group(2)]
    m = re.fullmatch(r"([A-Za-z])_([A-Za-z0-9]+)", name)
    if m:
        sub = m.group(2)
        return m.group(1), [sub if len(sub) == 1 else text(sub)]
    if len(name) == 1:
        return name, []
    return r"\mathit{" + name.replace("_", r"\_") + "}", []


def symbol(name: str, subscripts: list[str] | None = None) -> str:
    base, subs = symbol_parts(name)
    subs = subs + (subscripts or [])
    if not subs:
        return base
    return f"{base}_{{{','.join(subs)}}}"


@dataclass(frozen=True)
class _R:
    tex: str
    prec: int  # 1: sum/difference, 2: product, 3: unary minus, 4: atom
    negative: bool = False  # tex starts with a minus sign


class _Renderer:
    def __init__(self, analyzed: ParsedModel) -> None:
        self.symbols = analyzed.symbols

    # constant folding: scalar parameters and numeric literals collapse to numbers
    def fold(self, node: ast.Node) -> ast.Node:
        if isinstance(node, ast.Ref):
            param = self.symbols.params.get(node.name)
            if param is not None and not param.index_sets and param.scalar is not None:
                return ast.Num(param.scalar, node.start, node.end)
            return node
        if isinstance(node, ast.Paren):
            inner = self.fold(node.inner)
            return (
                inner
                if isinstance(inner, ast.Num | ast.Ref)
                else ast.Paren(inner, node.start, node.end)
            )
        if isinstance(node, ast.Neg):
            inner = self.fold(node.operand)
            if isinstance(inner, ast.Num):
                return ast.Num(-inner.value, node.start, node.end)
            return ast.Neg(inner, node.start, node.end)
        if isinstance(node, ast.Sum):
            return ast.Sum(node.bindings, self.fold(node.body), node.start, node.end)
        if isinstance(node, ast.BinOp):
            left, right = self.fold(node.left), self.fold(node.right)
            if isinstance(left, ast.Num) and isinstance(right, ast.Num):
                a, b = left.value, right.value
                value = {"+": a + b, "-": a - b, "*": a * b}.get(node.op)
                if value is None and b != 0:
                    value = a / b
                if value is not None:
                    return ast.Num(value, node.start, node.end)
            if node.op == "*":
                # coefficient first: x*2 -> 2x; merge nested numeric factors 2*(3*x) -> 6x
                if isinstance(right, ast.Num) and not isinstance(left, ast.Num):
                    left, right = right, left
                if (
                    isinstance(left, ast.Num)
                    and isinstance(right, ast.BinOp)
                    and right.op == "*"
                    and isinstance(right.left, ast.Num)
                ):
                    return ast.BinOp(
                        "*",
                        ast.Num(left.value * right.left.value, left.start, left.end),
                        right.right,
                        node.start,
                        node.end,
                    )
            return ast.BinOp(node.op, left, right, node.start, node.end)
        return node

    def render(self, node: ast.Node) -> str:
        return self._r(self.fold(node)).tex

    def _r(self, node: ast.Node) -> _R:
        if isinstance(node, ast.Num):
            tex = fmt_number(node.value)
            return _R(tex, 3 if node.value < 0 else 4, node.value < 0)
        if isinstance(node, ast.Ref):
            subs = [self._index(t) for t in node.indices or ()]
            tex = symbol(node.name, subs)
            param = self.symbols.params.get(node.name)
            if param is not None and not param.index_sets and param.scalar is None:
                tex = rf"\boxed{{{tex}}}"  # a value the user still has to provide
            return _R(tex, 4)
        if isinstance(node, ast.Paren):
            inner = self._r(node.inner)
            if inner.prec >= 2:
                return inner
            return _R(rf"\left({inner.tex}\right)", 4)
        if isinstance(node, ast.Neg):
            inner = self._r(node.operand)
            body = inner.tex if inner.prec >= 2 else rf"\left({inner.tex}\right)"
            if inner.negative:
                body = rf"\left({inner.tex}\right)"
            return _R(f"-{body}", 3, True)
        if isinstance(node, ast.Sum):
            heads = "".join(rf"\sum_{{{b.index} \in {text(b.set_name)}}} " for b in node.bindings)
            body_r = self._r(node.body)
            body_tex = body_r.tex if body_r.prec >= 2 else rf"\left({body_r.tex}\right)"
            return _R(heads + body_tex, 2)
        assert isinstance(node, ast.BinOp)
        if node.op in "+-":
            left = self._r(node.left)
            right = self._r(node.right)
            if node.op == "+":
                if right.negative:
                    return _R(f"{left.tex} - {right.tex[1:].lstrip()}", 1, left.negative)
                return _R(f"{left.tex} + {right.tex}", 1, left.negative)
            if right.negative:
                return _R(f"{left.tex} + {right.tex[1:].lstrip()}", 1, left.negative)
            right_tex = right.tex if right.prec >= 2 else rf"\left({right.tex}\right)"
            return _R(f"{left.tex} - {right_tex}", 1, left.negative)
        if node.op == "/":
            left, right = self._r(node.left), self._r(node.right)
            return _R(rf"\frac{{{left.tex}}}{{{right.tex}}}", 4, False)
        # multiplication
        left, right = self._r(node.left), self._r(node.right)
        if isinstance(node.left, ast.Num):
            v = node.left.value
            right_tex = right.tex if right.prec >= 2 else rf"\left({right.tex}\right)"
            if right.negative and right.prec >= 2:
                right_tex = rf"\left({right.tex}\right)"
            if v == 1:
                return _R(right_tex, 2, right.negative)
            if v == -1:
                return _R(f"-{right_tex}", 3, True)
            sep = r"\," if right_tex.startswith(("\\mathit", "\\sum", "\\left", "\\frac")) else ""
            return _R(f"{left.tex}{sep}{right_tex}", 2, v < 0)
        left_tex = left.tex if left.prec >= 2 and not left.negative else rf"\left({left.tex}\right)"
        right_tex = (
            right.tex if right.prec >= 2 and not right.negative else rf"\left({right.tex}\right)"
        )
        if left.negative and left.prec == 3:
            left_tex = left.tex
        return _R(rf"{left_tex}\,{right_tex}", 2, left.negative and left.prec == 3)

    def _index(self, tok: ast.IndexTok) -> str:
        if tok.quoted or not re.fullmatch(r"[A-Za-z_]\w*", tok.text) or len(tok.text) > 3:
            base = text(tok.text)
        else:
            base = tok.text
        if tok.offset:
            return f"{base}{tok.offset:+d}"
        return base


def _relation(sense: str) -> str:
    return {"<=": r"\le", ">=": r"\ge", "==": "="}[sense]


def _forall(bindings: list[ast.Binding]) -> str:
    if not bindings:
        return ""
    parts = [f"{b.index} \\in {text(b.set_name)}" for b in bindings]
    return r" \quad \forall\, " + r",\ ".join(parts)


def _index_letters(analyzed: ParsedModel) -> dict[str, str]:
    """Pick an index letter per set: the one the model itself uses most."""
    usage: dict[str, Counter[str]] = {}
    nodes: list[ast.Node] = [analyzed.objective]
    for pc in analyzed.constraints:
        for b in pc.bindings:
            usage.setdefault(b.set_name, Counter())[b.index] += 1
        nodes += [pc.lhs, pc.rhs]
    for root in nodes:
        for node in ast.walk(root):
            if isinstance(node, ast.Sum):
                for b in node.bindings:
                    usage.setdefault(b.set_name, Counter())[b.index] += 1
    letters: dict[str, str] = {}
    for set_name in analyzed.symbols.sets:
        counts = usage.get(set_name)
        letters[set_name] = counts.most_common(1)[0][0] if counts else set_name[0].lower()
    return letters


def _domain_rows(analyzed: ParsedModel) -> list[LatexRow]:
    letters = _index_letters(analyzed)
    groups: dict[str, list[str]] = {}
    rows: list[LatexRow] = []
    for v in analyzed.ir.variables:
        info = analyzed.symbols.vars[v.name]
        used: list[str] = []
        for set_name in info.index_sets:
            letter = letters.get(set_name, "i")
            while letter in used:
                letter += "'"
            used.append(letter)
        sym = symbol(v.name, used)
        forall = (
            r" \quad \forall\, "
            + r",\ ".join(
                f"{letter} \\in {text(s)}" for letter, s in zip(used, info.index_sets, strict=True)
            )
            if info.index_sets
            else ""
        )
        lo, hi = info.lower, info.upper
        if v.domain == "binary":
            domain = r"\in \{0, 1\}"
        elif lo == 0 and hi is None:
            domain = r"\in \mathbb{Z}_{\ge 0}" if v.domain == "integer" else r"\ge 0"
        elif lo is None and hi is None:
            domain = r"\in \mathbb{Z}" if v.domain == "integer" else r"\in \mathbb{R}"
        else:
            parts = []
            if lo is not None:
                parts.append(f"{fmt_number(lo)} \\le ")
            body = f"{''.join(parts)}{sym}"
            if hi is not None:
                body += f" \\le {fmt_number(hi)}"
            if v.domain == "integer":
                body += r",\ " + sym + r" \in \mathbb{Z}"
            rows.append(LatexRow(kind="domain", id=v.name, label=v.label, math=body + forall))
            continue
        if forall:
            rows.append(
                LatexRow(kind="domain", id=v.name, label=v.label, math=f"{sym} {domain}{forall}")
            )
        else:
            groups.setdefault(domain, []).append(sym)
    grouped = [
        LatexRow(kind="domain", id=None, label="", math=r",\ ".join(syms) + f" {domain}")
        for domain, syms in groups.items()
    ]
    return grouped + rows


def _legend_rows(analyzed: ParsedModel) -> list[LatexRow]:
    rows: list[LatexRow] = []
    letters = _index_letters(analyzed)
    for s in analyzed.symbols.sets.values():
        elements = s.elements
        shown = (
            [text(e) for e in elements]
            if len(elements) <= 6
            else [
                *(text(e) for e in elements[:3]),
                r"\dots",
                text(elements[-1]),
            ]
        )
        rows.append(
            LatexRow(
                kind="legend",
                id=s.name,
                label=s.label,
                math=f"{text(s.name)} = \\{{{', '.join(shown)}\\}}",
            )
        )
    for p in analyzed.symbols.params.values():
        if not p.index_sets:
            continue
        subs = []
        for set_name in p.index_sets:
            letter = letters.get(set_name, "i")
            while letter in subs:
                letter += "'"
            subs.append(letter)
        unit = f" ({p.unit})" if p.unit else ""
        rows.append(
            LatexRow(
                kind="legend",
                id=p.name,
                label=p.label,
                math=f"{symbol(p.name, subs)}: {text(p.label + unit)}",
            )
        )
    return rows


def render_latex(analyzed: ParsedModel) -> LatexOutput:
    r = _Renderer(analyzed)
    ir = analyzed.ir
    rows: list[LatexRow] = []
    op = r"\max" if ir.objective.sense == "maximize" else r"\min"
    rows.append(
        LatexRow(
            kind="objective",
            id=None,
            label=ir.objective.name,
            math=f"{op}\\ Z = {r.render(analyzed.objective)}",
        )
    )
    for pc in analyzed.constraints:
        con = ir.constraint_by_id(pc.id)
        assert con is not None
        math_tex = (
            f"{r.render(pc.lhs)} {_relation(con.sense)} {r.render(pc.rhs)}{_forall(pc.bindings)}"
        )
        rows.append(LatexRow(kind="constraint", id=con.id, label=con.name, math=math_tex))
    rows += _domain_rows(analyzed)
    legend = _legend_rows(analyzed)

    lines = [rf"{op} \quad & Z = {r.render(analyzed.objective)}"]
    constraint_rows = [row for row in rows if row.kind == "constraint"]
    for k, row in enumerate(constraint_rows):
        prefix = r"\text{s.t.} \quad " if k == 0 else ""
        lines.append(rf"{prefix}& {row.math} && {text(row.label)}")
    for k, row in enumerate(row for row in rows if row.kind == "domain"):
        prefix = r"\text{s.t.} \quad " if not constraint_rows and k == 0 else ""
        lines.append(f"{prefix}& {row.math}")
    if legend:
        lines.append(r"\text{where} \quad & " + legend[0].math)
        lines += [f"& {row.math}" for row in legend[1:]]
    document = "\\begin{aligned}\n" + " \\\\\n".join(lines) + "\n\\end{aligned}"
    return LatexOutput(document=document, rows=rows + legend)
