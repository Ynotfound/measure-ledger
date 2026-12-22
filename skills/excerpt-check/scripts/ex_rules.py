"""Validate a local column dictionary, entity aliases and per-metric unit tables."""
from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction

from ex_io import require, shape, text
from ex_values import Invalid, LANG, ratio, token, parse

BASE = ("id", "paper", "place", "metric", "value", "unit")


def sequence(a, label):
    require(type(a) is list, f"{label} must be a list")
    return [token(text(v, label)) for v in a]


def insert(table, key, target):
    k = token(text(key))
    require(k not in table, f"repeated or ambiguous alias {k!r}")
    table[k] = target


def canonical(s, label):
    require(s == token(text(s, label)), f"use a trimmed NFC string for {label}")
    return s


@dataclass(frozen=True)
class Unit:
    name: str
    scale: Fraction
    shift: Fraction

    def formulas(self, kind):
        f = {"location": f"x * ({self.scale}) + ({self.shift})"}
        if kind == "pm":
            f["spread"] = f"delta * ({self.scale})"
        return f


class Metric:
    def __init__(self, definition):
        shape(definition, ("units", "target", "places"), ("min", "max"))
        self.target = canonical(definition["target"], "target")
        self.places = definition["places"]
        require(type(self.places) is int and 0 <= self.places <= 15, "places must be 0..15")
        self.lo = ratio(definition["min"]) if "min" in definition else None
        self.hi = ratio(definition["max"]) if "max" in definition else None
        if self.lo is not None and self.hi is not None:
            require(self.lo <= self.hi, "reversed target limits")
        table = definition["units"]
        require(type(table) is dict and self.target in table, "include target as a canonical unit")
        self.units = {}
        for unit, rule in table.items():
            name = canonical(unit, "unit")
            shape(rule, ("factor",), ("offset", "aliases"))
            conv = Unit(name, ratio(rule["factor"]), ratio(rule.get("offset", "0")))
            require(conv.scale > 0, "affine conversions require positive factors")
            insert(self.units, name, conv)
            for alias in sequence(rule.get("aliases", []), "unit aliases"):
                insert(self.units, alias, conv)
        require(self.units[self.target] == Unit(self.target, Fraction(1), Fraction(0)),
                "target unit cannot change the reading")

    def convert(self, value, unit, system):
        conv = self.units.get(token(unit))
        if conv is None:
            raise Invalid("U01.unknown_unit")
        raw = parse(value, system)
        y = raw.convert(conv.scale, conv.shift)
        return y, {"unit": conv.name, "input": raw.encoded(self.places)["exact"],
                   "factor": str(conv.scale), "offset": str(conv.shift),
                   "formula": conv.formulas(raw.kind), "target": self.target,
                   "places": self.places, "result": y.encoded(self.places)}


class Rules:
    def __init__(self, obj):
        shape(obj, ("version", "case_id", "identity", "sources", "metrics"),
              ("columns", "aliases", "missing", "evidence"))
        require(type(obj["version"]) is int and obj["version"] == 1, "need plan version 1")
        self.case = text(obj["case_id"], "case_id")
        self.context = sequence(obj["identity"], "identity")
        self.fields = list(BASE) + self.context
        require(len(set(self.fields)) == len(self.fields) and self.context,
                "choose distinct experiment identity fields outside the reserved columns")
        self.key_fields = ["paper", "place", "metric"] + self.context
        headers = obj.get("columns", {})
        shape(headers, (), self.fields)
        self.lookup = {}
        for field in self.fields:
            insert(self.lookup, field, field)
            for name in sequence(headers.get(field, []), "column aliases"):
                insert(self.lookup, name, field)

        nulls = obj.get("missing", [""])
        require(isinstance(nulls, list) and all(isinstance(n, str) for n in nulls),
                "missing must contain strings")
        self.missing = {token(x) for x in nulls} | {""}
        require(not self.missing.intersection({"0", "1"}), "0 and 1 are not missing markers")
        aliases = obj.get("aliases", {})
        shape(aliases, (), self.key_fields)
        self.aliases = {}
        for field, values in aliases.items():
            require(type(values) is dict, "entity aliases must be objects")
            d = self.aliases[field] = {}
            for alias, dest in values.items():
                insert(d, alias, canonical(dest, field))
            require(not set(d).intersection(d.values()), f"alias chain or cycle in {field}")
            require(not self.missing.intersection(set(d) | set(d.values())), "alias is missing")

        require(type(obj["metrics"]) is dict and obj["metrics"], "empty metric table")
        self.metrics = {canonical(k, "metric"): Metric(v) for k, v in obj["metrics"].items()}
        synonyms = self.aliases.get("metric", {})
        require(not self.metrics.keys() & synonyms.keys() and
                all(m in self.metrics for m in synonyms.values()), "bad metric alias")
        require(not self.metrics.keys() & self.missing, "metric marked missing")
        self.sources = obj["sources"]
        require(type(self.sources) is list and self.sources, "add at least one input file")
        names = set()
        for source in self.sources:
            shape(source, ("file",), ("numbers", "encoding", "number_column", "formats"))
            name = text(source["file"], "file")
            require(name not in names, "input file listed twice")
            names.add(name)
            if "numbers" in source:
                require("number_column" not in source and "formats" not in source,
                        "choose either one number format or a source label column")
                require(text(source["numbers"]) in LANG, "declare the numeric convention")
            else:
                col = canonical(source.get("number_column"), "number_column")
                require(col not in self.lookup, "number_column must be a separate column")
                fmts = source.get("formats")
                require(type(fmts) is dict and fmts, "add a formats mapping for row labels")
                for code, lang in fmts.items():
                    require(canonical(code, "locale") not in self.missing and text(lang) in LANG,
                            "invalid numeric convention mapping")
        self.evidence = obj.get("evidence")
        if "evidence" in obj:
            shape(self.evidence, ("file", "policy"))
            require(self.evidence["policy"] in ("required", "if_present"), "invalid evidence policy")
            text(self.evidence["file"], "evidence file")

    def map_row(self, row):
        """Do not silently choose between two versions of a field."""
        unknown, mapped, columns, problems = [], {}, {}, []
        for label in row:
            dest = self.lookup.get(token(label))
            if dest is None:
                unknown.append(label)
            else:
                columns.setdefault(dest, []).append(label)
        for dest in self.fields:
            options = columns.get(dest, [])
            if len(options) != 1:
                problems.append("F01." + ("ambiguous." if options else "absent.") + dest)
                continue
            raw = row[options[0]]
            value = token(raw or "")
            if value in self.missing:
                problems.append("F02.missing." + dest)
                continue
            mapped[dest] = self.aliases.get(dest, {}).get(value, value)
        return mapped, columns, unknown, problems

    def key(self, fields):
        if not all(k in fields for k in self.key_fields):
            return None
        return tuple(fields[k] for k in self.key_fields)
