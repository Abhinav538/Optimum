"""A deliberately conservative unit / dimension sanity check.

Units in the IR are free text ("hours", "$/unit", "labor hours per table"). We map
words onto a handful of physical *dimensions* (time, money, mass, ...) and treat
every other word as a count, which cancels freely: "$/table x tables" is money.
That keeps the check high-precision: it flags genuine mix-ups like adding hours
to dollars, without nagging about "tables" vs "units".

Calendar periods (day, week, month, year) are a dimension of their own, separate from
durations (hours, minutes), and one power of a period is forgiven (:func:`same_dimension`):
in a plan by month, "450 bikes per month" limits the bikes built in month t.
"""

from __future__ import annotations

import re

Dim = dict[str, int]  # dimension -> exponent; {} is a pure count

_DIMENSIONS: dict[str, tuple[str, ...]] = {
    "time": ("hour", "hr", "minute", "min", "second", "sec"),
    "period": ("day", "week", "month", "year"),
    "money": ("$", "usd", "dollar", "eur", "euro", "€", "gbp", "£", "cent", "inr", "₹", "yen", "¥"),
    "mass": ("kg", "kilogram", "gram", "mg", "ton", "tonne", "lb", "pound", "oz", "ounce"),
    "volume": ("liter", "litre", "ml", "gallon", "gal", "barrel", "bbl", "m3", "cubic"),
    "length": ("km", "kilometer", "mile", "meter", "metre", "cm", "ft", "foot", "feet"),
    "energy": ("kwh", "mwh", "joule", "kj", "calorie", "kcal", "cal", "btu"),
}
_WORD_TO_DIM = {word: dim for dim, words in _DIMENSIONS.items() for word in words}
_SCALE_WORDS = {"thousand", "thousands", "k", "million", "millions", "m$", "hundred", "billion"}


def _singular(word: str) -> str:
    if word in _WORD_TO_DIM:
        return word
    if word.endswith("ies") and len(word) > 4:
        return word[:-3] + "y"
    if word.endswith("s") and len(word) > 3 and not word.endswith("ss"):
        return word[:-1]
    return word


def _part_dim(part: str) -> Dim:
    words = [w for w in re.split(r"[\s*·×]+", part.strip()) if w]
    dim: Dim = {}
    for word in words:
        w = _singular(word)
        if w in _SCALE_WORDS or word in _SCALE_WORDS:
            continue
        d = _WORD_TO_DIM.get(w)
        if d:
            dim[d] = dim.get(d, 0) + 1
    return dim


def parse_unit(text: str | None) -> Dim | None:
    """Dimension of a unit string, or None if no unit was given."""
    if text is None:
        return None
    t = text.lower().strip()
    if not t:
        return None
    t = t.replace("$", " $ ").replace("€", " € ").replace("£", " £ ")
    t = re.sub(r"\bper\b", "/", t)
    # A group right after "/" is a denominator: "$/(case·mile)" is $ per case per mile.
    t = re.sub(r"/\s*\(([^()/]*)\)", r"/ \1 ", t)
    t = re.sub(r"\(.*?\)", " ", t)  # any other group is a note: "hours (overtime)"
    t = re.sub(r"\bof\b.*?(?=/|$)", " ", t)  # "units of product A / hour" -> "units / hour"
    parts = t.split("/")
    out = _part_dim(parts[0])
    for part in parts[1:]:
        for d, e in _part_dim(part).items():
            out[d] = out.get(d, 0) - e
    return {d: e for d, e in out.items() if e != 0}


def multiply(a: Dim, b: Dim, sign: int = 1) -> Dim:
    out = dict(a)
    for d, e in b.items():
        out[d] = out.get(d, 0) + sign * e
    return {d: e for d, e in out.items() if e != 0}


def same_dimension(a: Dim, b: Dim) -> bool:
    """Whether two dimensions agree, up to one power of a calendar period.

    In a plan by period, a rate per period and the amount in one period are the same
    number: "450 bikes per month" limits the bikes built in month t, and "$15 per bike per
    month" times the bikes in stock is that month's cost. Durations are not forgiven:
    "units per hour" needs a number of hours to become units.
    """
    return multiply(a, b, -1) in ({}, {"period": 1}, {"period": -1})


def describe(dim: Dim) -> str:
    if not dim:
        return "a count"
    num = [d if e == 1 else f"{d}^{e}" for d, e in sorted(dim.items()) if e > 0]
    den = [d if e == -1 else f"{d}^{-e}" for d, e in sorted(dim.items()) if e < 0]
    text = "·".join(num) if num else "1"
    if den:
        text += "/" + "·".join(den)
    return text
