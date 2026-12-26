"""Independent evidence from original paper tables with a single CSV/TSV header."""
from __future__ import annotations

from pathlib import Path
import re

from ex_io import MAX_ROWS, require, rows, shape, text
from ex_rules import canonical
from ex_values import LANG, Invalid, token

UNIT = re.compile(r"[^()\[\]\r\n]+?(?:\(([^()\[\]]+)\)|\[([^()\[\]]+)\])")


def unpack_index(obj):
    if type(obj) is list:
        return obj, []
    shape(obj, ("version", "tables"), ("anchors",))
    require(type(obj["version"]) is int and obj["version"] == 1, "need evidence version 1")
    tables = obj["tables"]
    require(type(tables) is list and 0 < len(tables) <= 500, "need 1 to 500 evidence tables")
    return obj.get("anchors", []), tables


def separate(fs, name, taken):
    """Reject a second name for an input, including hard links and case variants."""
    path = fs.base / name
    require(name not in taken and all(not path.samefile(fs.base / old)
                                      for old in taken if (fs.base / old).exists()),
            "use an independent original table, separate from extraction and other inputs")


def canonical_field(rules, field, value):
    k = token(value)
    require(k not in rules.missing, f"missing {field} in original table")
    return rules.aliases.get(field, {}).get(k, k)


def columns(spec, rules, labels):
    ctx = spec["context"]
    shape(ctx, rules.context)
    used = {text(spec["key_column"])}
    used.update(text(x) for x in ctx.values())
    require(len(set(ctx.values())) == len(ctx), "distinct fields need distinct context columns")
    measures = spec["measures"]
    require(type(measures) is list and measures, "expected measured columns")
    mapped, unit_cols, names = {}, set(), set()
    for m in measures:
        shape(m, ("column", "metric"), ("unit_column",))
        name = text(m["column"])
        metric = text(m["metric"])
        require(metric in rules.metrics, f"unknown metric for {name}")
        require(name not in mapped and metric not in names, "duplicate column or metric")
        names.add(metric)
        heading = UNIT.fullmatch(name)
        unit = token(heading[1] or heading[2]) if heading else None
        if not heading:
            require(not any(x in name for x in "()[]"), "ambiguous unit in table header")
        unit_col = None
        if "unit_column" in m:
            unit_col = text(m["unit_column"])
            unit_cols.add(unit_col)
        require(unit or unit_col, f"need a delimited header unit or unit_column for {name}")
        mapped[name] = (metric, unit, unit_col)
    require(not (used & unit_cols or (used | unit_cols) & mapped.keys()),
            "do not reuse a value column for keys, context or units")
    needed = used | unit_cols | mapped.keys()
    require(needed <= labels.keys(), f"missing original columns {sorted(needed - labels.keys())}")
    return mapped, sorted(labels.keys() - needed)


def convert_cell(rule, metric, cell, anchor):
    name, header_unit, unit_col = rule
    unit = token(cell[unit_col]) if unit_col else header_unit
    anchor["unit"] = unit
    if header_unit and unit_col:
        if header_unit not in metric.units or unit not in metric.units:
            raise Invalid("E01.unknown_source_unit")
        if metric.units[header_unit] != metric.units[unit]:
            raise Invalid("E01.unit_disagreement")
    if unit not in metric.units:
        raise Invalid("E01.unknown_source_unit")
    if anchor.get("missing"):
        raise Invalid("E01.missing_cell")
    try:
        y, steps = metric.convert(anchor["excerpt"], unit, anchor["numbers"])
    except Invalid as exc:
        anchor["parse_error"] = str(exc)
        raise Invalid("E01.unreadable_value") from exc
    anchor["conversion"] = steps
    if not y.inside(metric.lo, metric.hi):
        raise Invalid("E01.source_outside_limits")
    return y


def index_tables(refs, fs, rules, tables, reserved):
    summaries = []
    for spec in tables:
        shape(spec, ("file", "paper", "prefix", "key_column", "context", "numbers", "measures"),
              ("encoding",))
        name = text(spec["file"])
        require(Path(name).suffix.lower() in (".csv", ".tsv"), "use an original CSV or TSV")
        paper = canonical(spec["paper"], "paper")
        require(paper not in rules.missing and paper not in rules.aliases.get("paper", {}),
                "use the canonical paper ID")
        prefix = canonical(spec["prefix"], "prefix")
        system = text(spec["numbers"])
        require(system in LANG, "bad table number convention")
        raw = fs.read(name, spec.get("encoding", "utf-8-sig"))
        separate(fs, name, reserved)
        reserved.add(name)
        count, errors = 0, 0
        first = len(refs.items)
        for count, lines, cell in rows(name, raw):
            if count == 1:
                mapped, unused = columns(spec, rules, cell)
                position = {k: j for j, k in enumerate(cell, 1)}
                header_end = lines[0] - 1
            require(len(refs.items) + len(mapped) <= MAX_ROWS, "too many source anchors")
            row_key = token(cell[spec["key_column"]])
            require(row_key not in rules.missing, f"missing row key in {name} record {count}")
            place = prefix + row_key
            require(place not in rules.aliases.get("place", {}) and place not in rules.missing,
                    "form the canonical locator with prefix and row key")
            source_ctx = {k: cell[v] for k, v in spec["context"].items()}
            ctx = {k: canonical_field(rules, k, v) for k, v in source_ctx.items()}
            for col, rule in mapped.items():
                metric, header_unit, unit_col = rule
                ident = {"paper": paper, "place": place, "metric": metric, **ctx}
                key = rules.key(ident)
                require(key not in refs.index, f"duplicate anchor identity at {name} record {count}")
                tag = f"S{len(refs.items) + 1:05d}"
                refs.index[key] = tag
                refs.by_place.setdefault(key[:2], []).append(tag)
                item = refs.items[tag] = {
                    "file": name, "identity": ident, "numbers": system, "record": count,
                    "line": lines[0], "lines": lines, "header_lines": [1, header_end],
                    "row": {"column": spec["key_column"], "raw": cell[spec["key_column"]]},
                    "context": source_ctx, "context_columns": spec["context"],
                    "column": col, "column_number": position[col], "excerpt": cell[col],
                    "header_unit": header_unit, "unit_column": unit_col,
                    "raw_unit": cell[unit_col] if unit_col else None,
                }
                if token(cell[col]) in rules.missing:
                    item["missing"] = True
                try:
                    refs.readings[tag] = convert_cell(rule, rules.metrics[metric], cell, item)
                except Invalid as exc:
                    item["error"] = str(exc)
                    errors += 1
        require(count, "empty original table " + name)
        summaries.append({"file": name, "rows": count, "cells": len(refs.items) - first,
                          "errors": errors, "unmapped": unused})
    return summaries
