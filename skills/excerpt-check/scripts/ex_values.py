"""Small, explicit notation grammar. No implicit locale and no binary floats."""
from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
import re
import unicodedata

LANG = {
    "point": (".", ""), "comma": (",", ""),
    "us": (".", ","), "eu": (",", "."),
    "space_point": (".", " "), "space_comma": (",", " "),
}
SCRIPTS = "⁺⁻⁰¹²³⁴⁵⁶⁷⁸⁹"
SCRIPT_MAP = str.maketrans(SCRIPTS, "+-0123456789")
FULLWIDTH = str.maketrans("０１２３４５６７８９．，＋－＜＞（）−≤≥", "0123456789.,+-<>()-≤≥")
# A range separator must not consume a sign on a scientific exponent.
SEP = re.compile(r"\s*(?:[–—~～…]|\.\.|\bto\b|至|(?<=[0-9)])-(?=[-+]?[0-9.,])|(?<=\s)-(?=\s))\s*")
LIMIT = 400


class Invalid(ValueError):
    """A stable reason code for one input, safe to include in a report."""


def token(x: str) -> str:
    """Preserve case, superscripts, internal spaces and all significant punctuation."""
    return unicodedata.normalize("NFC", x.strip())


def notation(s: str) -> str:
    s = token(s).translate(FULLWIDTH).replace("\u202f", " ").replace("\xa0", " ")
    if len(s) > LIMIT:
        raise Invalid("N01.too_long")
    s = re.sub(r"([x×·*])\s*10([" + SCRIPTS + r"]+)",
               lambda m: "e" + m[2].translate(SCRIPT_MAP), s)
    s = re.sub(r"[x×·*]\s*10\s*\^\s*([+-]?[0-9]+)", r"e\1", s)
    return re.sub(r"(?<=[0-9)])\s+([eE][+-]?[0-9]+)", r"\1", s)


def parts(s: str, system: str) -> tuple[Fraction, int]:
    """Return the value and the base-ten power of its last written place."""
    if system not in LANG:
        raise Invalid("N01.unknown_number_format")
    mark, group = LANG[system]
    m = re.fullmatch(r"([+-]?)([0-9., ]+)(?:[eE]([+-]?[0-9]{1,3}))?", s)
    if not m:
        raise Invalid("N01.invalid_number")
    sign, mantissa, power = m.groups()
    p = int(power or 0)
    if abs(p) > 100 or len(mantissa) > 100:
        raise Invalid("N01.number_limit")
    whole, sep, tail = mantissa.partition(mark)
    if sep and not re.fullmatch(r"[0-9]+", tail):
        raise Invalid("N01.decimal_rule")
    if not whole and tail:
        whole = "0"
    if group and group in whole:
        if not re.fullmatch(r"[0-9]{1,3}(?:" + re.escape(group) + r"[0-9]{3})+", whole):
            raise Invalid("N01.grouping")
        whole = whole.replace(group, "")
    if not re.fullmatch("[0-9]+", whole):
        raise Invalid("N01.decimal_rule")
    exp = p - len(tail)
    return int(sign + whole + tail) * Fraction(10) ** exp, exp


def ratio(x: str) -> Fraction:
    """Config values use a point or an integer ratio, e.g. 5/9."""
    if not isinstance(x, str) or not x.strip() or len(x) > 100:
        raise ValueError("write constants as bounded strings")
    if re.fullmatch(r"[+-]?[0-9]+/[1-9][0-9]*", x):
        return Fraction(x)
    return parts(x, "point")[0]


def fixed(v: Fraction, places: int) -> str:
    """Round once for display. Exact ties go to an even last digit."""
    scale = 10**places
    q, r = divmod(abs(v.numerator) * scale, v.denominator)
    q += 2 * r > v.denominator or (2 * r == v.denominator and q % 2 == 1)
    sign = "-" if v < 0 and q else ""
    if not places:
        return sign + str(q)
    return f"{sign}{q // scale}.{q % scale:0{places}d}"


@dataclass(frozen=True)
class Reading:
    kind: str
    values: tuple[Fraction, ...]

    def convert(self, factor: Fraction, offset: Fraction) -> Reading:
        if factor <= 0:
            raise Invalid("U01.nonpositive_scale")
        values = tuple(x * factor + (0 if i == 1 and self.kind == "pm" else offset)
                       for i, x in enumerate(self.values))
        return Reading(self.kind, values)

    def fields(self) -> dict[str, Fraction]:
        names = {"pm": ("value", "delta"), "range": ("low", "high"),
                 "point": ("value",)}.get(self.kind, ("bound",))
        return dict(zip(names, self.values, strict=True))

    def encoded(self, places: int) -> dict:
        d = self.fields()
        return {"kind": self.kind, "exact": {k: str(v) for k, v in d.items()},
                "display": {k: fixed(v, places) for k, v in d.items()}}

    def inside(self, lower: Fraction | None, upper: Fraction | None) -> bool:
        # Limits test reported endpoints, point values or bound thresholds.
        # A reported spread is not a hard interval.
        tested = self.values if self.kind == "range" else self.values[:1]
        return all((lower is None or x >= lower) and (upper is None or x <= upper)
                   for x in tested)


def parse(value: str, system: str) -> Reading:
    s = notation(value)
    if not s:
        raise Invalid("N01.empty")

    def number(raw: str) -> Fraction:
        return parts(raw.strip(), system)[0]

    bound = re.fullmatch(r"(<=|>=|[<>≤≥])\s*(.+)", s)
    if bound:
        kind = {"≤": "<=", "≥": ">="}.get(bound[1], bound[1])
        return Reading(kind, (number(bound[2]),))
    # 1.24(5)e2 means 124 with an absolute spread of 5.
    pm = re.fullmatch(r"([+-]?[0-9., ]+)\(([0-9]{1,50})\)([eE][+-]?[0-9]{1,3})?", s)
    if pm:
        a, exp = parts(pm[1] + (pm[3] or ""), system)
        return Reading("pm", (a, int(pm[2]) * Fraction(10) ** exp))
    terms = re.split(r"±|\+/-", s)
    if len(terms) == 2:
        a, d = map(number, terms)
        if d < 0:
            raise Invalid("N02.negative_spread")
        return Reading("pm", (a, d))
    if len(terms) > 2:
        raise Invalid("N02.multiple_spreads")
    # Accept explicit delimiters. Commas belong to the number grammar.
    if s.startswith("[") and s.endswith("]") and ";" in s:
        terms = s[1:-1].split(";")
    else:
        terms = SEP.split(s)
    if len(terms) == 2:
        lo, hi = map(number, terms)
        if lo > hi:
            raise Invalid("N02.reversed_range")
        return Reading("range", (lo, hi))
    if len(terms) > 2:
        raise Invalid("N02.multiple_ranges")
    return Reading("point", (number(s),))
