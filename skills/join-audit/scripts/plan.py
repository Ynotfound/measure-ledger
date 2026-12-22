"""Explicit roles, key matching and parsing. No fuzzy keys or implicit imputation."""
from __future__ import annotations

from decimal import Decimal, InvalidOperation, localcontext
from fractions import Fraction
import re

from tables import require

NUMBER = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]{1,3})?")


def number(text):
    if isinstance(text, bool) or len(str(text)) > 64 or not NUMBER.fullmatch(str(text)):
        raise ValueError("expected a finite decimal")
    try:
        value = Decimal(str(text))
    except InvalidOperation as e:
        raise ValueError("expected a finite decimal") from e
    require(-100 <= value.as_tuple().exponent <= 100 and value.adjusted() <= 100,
            "decimal outside supported range")
    return Fraction(value)


def as_text(q, places=3):
    if q is None:
        return "—"
    with localcontext() as ctx:
        ctx.prec = 240
        x = Decimal(q.numerator) / Decimal(q.denominator)
        s = f"{x:.{places}f}"
        return f"{x:.{max(places, 2)}e}" if x and not Decimal(s) else s


def _fields(spec, needed, optional=()):
    require(type(spec) is dict, "a plan section must be an object")
    extra = set(spec) - set(needed) - set(optional)
    missing = set(needed) - set(spec)
    require(not extra and not missing, f"unknown keys {sorted(extra)}, missing keys {sorted(missing)}")


def _label(name):
    return (isinstance(name, str) and bool(name.strip()) and len(name) <= 160
            and name.isprintable())


def _markers(value):
    require(type(value) is list and all(isinstance(x, str) for x in value),
            "missing markers must be a list of strings")
    return set(value)


def _source(block, lookup=False):
    _fields(block, ["path", "on"] if lookup else ["path"],
            ["table", "equal"] if lookup else ["table", "grain"])
    require(_label(block["path"]), "invalid source path")
    if "table" in block:
        require(_label(block["table"]), "invalid table name")


def validate(plan):
    _fields(plan, ["data", "metrics"], ["title", "lookup", "group", "missing", "trim", "digits"])
    _source(plan["data"])
    if "title" in plan:
        require(_label(plan["title"]), "invalid title")
    if "group" in plan:
        require(_label(plan["group"]), "invalid group")
    require(type(plan.get("trim", False)) is bool, "trim must be true or false")
    places = plan.get("digits", 3)
    require(type(places) is int and 0 <= places <= 10, "digits must be 0 through 10")
    _markers(plan.get("missing", []))
    grain = plan["data"].get("grain", [])
    require(type(grain) is list and all(map(_label, grain)) and len(grain) == len(set(grain)),
            "grain must list unique column names")
    if "lookup" in plan:
        dim = plan["lookup"]
        _source(dim, True)
        require("group" in plan, "a lookup supplies one group field")
        require(dim.get("equal", "hold") in ("hold", "fold"), "equal must be hold or fold")
        on = dim["on"]
        require(type(on) is dict and on and all(map(_label, on)) and all(map(_label, on.values()))
                and len(on) == len(set(on.values())), "on must map distinct data to lookup fields")
    metrics = plan["metrics"]
    require(type(metrics) is dict and 1 <= len(metrics) <= 12, "define 1 to 12 metrics")
    for k, m in metrics.items():
        require(_label(k), "invalid metric column")
        _fields(m, ["unit"], ["range", "missing", "scale", "unit_field"])
        require(_label(m["unit"]), "declare a unit or use a documented label for unitless data")
        _markers(m.get("missing", []))
        bounds = m.get("range", [None, None])
        require(type(bounds) is list and len(bounds) == 2, "range must be [min, max]")
        low, high = (None if x is None else number(x) for x in bounds)
        require(low is None or high is None or low <= high, "reversed inclusive range")
        if "scale" in m or "unit_field" in m:
            factors = m.get("scale")
            require(_label(m.get("unit_field")) and type(factors) is dict and factors
                    and all(_label(u) and 0 < number(x) <= 10**18 for u, x in factors.items()),
                    "use a unit_field and positive scale factors")
            require(all(number(x) >= Fraction(1, 10**18) for x in factors.values()),
                    "unit scale too small")
            if m["unit"] in factors:
                require(number(factors[m["unit"]]) == 1, "inconsistent base unit scale")


def check_columns(plan, snapshots):
    fields = set(plan["data"].get("grain", [])) | set(plan["metrics"])
    fields |= {spec["unit_field"] for spec in plan["metrics"].values() if "unit_field" in spec}
    if "lookup" in plan:
        on = plan["lookup"]["on"]
        fields |= set(on)
        bad = (set(on.values()) | {plan["group"]}) - set(snapshots["lookup"]["columns"])
        require(not bad, f"absent lookup fields {sorted(bad)}")
    elif "group" in plan:
        fields.add(plan["group"])
    bad = fields - set(snapshots["data"]["columns"])
    require(not bad, f"absent data fields {sorted(bad)}")


class Parser:
    def __init__(self, plan):
        self.trim = plan.get("trim", False)
        self.absent = {None, ""} | _markers(plan.get("missing", []))
        self.rules = {}
        for col, m in plan["metrics"].items():
            bounds = [None if x is None else number(x) for x in m.get("range", [None, None])]
            scales = {u: number(x) for u, x in m.get("scale", {}).items()}
            self.rules[col] = (set(m.get("missing", [])), bounds, m.get("unit_field"), scales)

    def text(self, value):
        if self.trim and value is not None:
            value = value.strip()
        return None if value in self.absent else value

    def key(self, row, fields):
        group = tuple(self.text(row[f]) for f in fields)
        return None if None in group else group

    def measure(self, row, metric):
        markers, (low, high), field, factors = self.rules[metric]
        raw = self.text(row[metric])
        if raw is None or raw in markers:
            return "missing", None
        try:
            result = number(raw)
        except ValueError:
            return "invalid_number", None
        if field is not None:
            unit = self.text(row[field])
            if unit not in factors:
                return "unknown_unit", None
            result *= factors[unit]
        if (low is not None and result < low) or (high is not None and result > high):
            return "out_of_range", result
        return "ok", result
