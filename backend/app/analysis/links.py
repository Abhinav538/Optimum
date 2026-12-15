"""Connect compiled rows back to the numbers a user can see and change.

The analyses work on compiled rows ("labor", "supply[Seattle]"), but the UI talks about
sliders ("Available labor: 160 hours"). A row's right-hand side is *linked* to a tunable
when it is exactly one number: a literal (``<= 160``) or one parameter entry
(``<= supply[i]``). Linked rows get the tunable's unit, report their limit in the tunable's
terms, and a suggested fix can be applied by moving that slider.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.analysis.tunables import Tunable
from app.ir import expr as ast
from app.ir.compiler import CompiledModel, RowInstance
from app.ir.validate import AnalyzedModel
from app.solvers.base import clean


@dataclass(frozen=True)
class RowLink:
    tunable: Tunable
    offset: float  # tunable value - row rhs (non-zero only when the lhs has a constant term)

    def to_limit(self, rhs: float) -> float:
        """A row right-hand side expressed as the tunable's value."""
        return clean(rhs + self.offset)


def row_links(analyzed: AnalyzedModel, tunables: list[Tunable]) -> dict[int, RowLink]:
    by_id = {t.id: t for t in tunables}
    ir = analyzed.ir
    parsed = {pc.id: pc for pc in analyzed.constraints}
    links: dict[int, RowLink] = {}
    for row in analyzed.compiled.rows:
        pc = parsed.get(row.constraint_id)
        con = ir.constraint_by_id(row.constraint_id)
        if pc is None or con is None:
            continue
        rhs = ast.unparen(pc.rhs)
        tid: str | None = None
        if isinstance(rhs, ast.Num):
            tid = f"lit:/constraints/{ir.constraints.index(con)}/rhs:{rhs.start}"
        elif isinstance(rhs, ast.Ref) and rhs.name in analyzed.symbols.params:
            env = {b.index: row.key[i] for i, b in enumerate(pc.bindings) if i < len(row.key)}
            key: list[str] = []
            for tok in rhs.indices or ():
                if tok.offset:
                    key = []
                    tid = None
                    break
                key.append(tok.text if tok.quoted else env.get(tok.text, tok.text))
            else:
                tid = f"param:{rhs.name}" + (f"[{','.join(key)}]" if key else "")
        tunable = by_id.get(tid) if tid else None
        if tunable is not None and tunable.kind == "rhs":
            links[row.index] = RowLink(tunable, tunable.value - row.rhs)
    return links


# ------------------------------------------------------------------------------ text


def _num(value: float) -> str:
    value = clean(value)
    if float(value).is_integer() and abs(value) < 1e15:
        return f"{int(value):,}"
    return f"{value:,.6g}"


def format_row(compiled: CompiledModel, row: RowInstance, max_terms: int = 6) -> str:
    """'2x + y ≤ 160' with variable labels; long rows are shortened with '…'."""
    parts: list[str] = []
    for j, c in list(row.coefs.items())[:max_terms]:
        name = compiled.variables[j].label
        mag = abs(c)
        coef = "" if mag == 1 else _num(mag) + ("" if len(name) == 1 else "·")
        term = f"{coef}{name}"
        if not parts:
            parts.append(f"−{term}" if c < 0 else term)
        else:
            parts.append(f"− {term}" if c < 0 else f"+ {term}")
    if len(row.coefs) > max_terms:
        parts.append("+ …")
    rel = {"<=": "≤", ">=": "≥"}.get(row.sense, "=")
    return f"{' '.join(parts)} {rel} {_num(row.rhs)}"


def format_number(value: float) -> str:
    return _num(value)


_PREFIX_UNITS = {"$", "€", "£", "¥", "₹"}

# Plurals that the suffix rules below would get wrong.
_IRREGULAR = {
    "people": "person", "children": "child", "men": "man", "women": "woman",
    "feet": "foot", "teeth": "tooth", "mice": "mouse", "geese": "goose",
    "loaves": "loaf", "halves": "half", "shelves": "shelf", "calves": "calf",
    "leaves": "leaf", "wolves": "wolf", "thieves": "thief", "knives": "knife",
    "lives": "life", "wives": "wife",
}  # fmt: skip
_INVARIANT = {"series", "species", "sheep", "fish", "deer", "aircraft", "data", "news"}
_IE_WORDS = {"calories", "cookies", "movies", "brownies", "pies", "ties", "smoothies"}
_OE_WORDS = {"shoes", "toes", "canoes", "hoes", "oboes"}


def singular_unit(unit: str) -> str:
    """'hours' -> 'hour', 'batteries' -> 'battery', '$' -> '$1': the unit after "per".

    Units are free text from the model, so anything that is not a single plural word
    ('kg', 'tons of steel', '$/unit') is returned unchanged.
    """
    u = unit.strip()
    if u in _PREFIX_UNITS:
        return f"{u}1"
    if not u.isascii() or not u.isalpha() or len(u) <= 3:
        return u
    lower = u.lower()
    if lower in _INVARIANT:
        return u
    if lower in _IRREGULAR:
        single = _IRREGULAR[lower]
    elif lower.endswith("ies") and lower not in _IE_WORDS:
        single = lower[:-3] + "y"
    elif lower.endswith(("ches", "shes", "xes", "sses", "zzes")) or (
        lower.endswith("oes") and lower not in _OE_WORDS
    ):
        single = lower[:-2]
    elif lower.endswith(("ss", "us", "is")) or not lower.endswith("s"):
        return u
    else:
        single = lower[:-1]
    if u.isupper():
        return single.upper()
    return single[0].upper() + single[1:] if u[0].isupper() else single


def is_currency(unit: str | None) -> bool:
    return unit is not None and unit.strip() in _PREFIX_UNITS


def format_money(value: float) -> str:
    """Whole amounts stay bare (3,600); others show cents (288.80, 0.125), as the UI does."""
    value = clean(value)
    if float(value).is_integer() or value < 1e-4:
        return _num(value)
    if value >= 1:
        return f"{value:,.2f}"
    whole, frac = f"{value:.4f}".rstrip("0").split(".")
    return f"{whole}.{frac.ljust(2, '0')}"


def format_amount(value: float, unit: str | None) -> str:
    """'$3,600', '40 hours' or '12.5' for a number with an optional unit."""
    number = _num(value)
    if not unit:
        return number
    if unit.strip() in _PREFIX_UNITS:
        return f"{'-' if value < 0 else ''}{unit.strip()}{format_money(abs(value))}"
    return f"{number} {unit}"
