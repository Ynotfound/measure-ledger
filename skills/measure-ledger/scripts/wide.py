"""Map declared measurement columns to a traceable long-form audit, offline."""

from __future__ import annotations

import argparse
from collections import Counter
import csv
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import sys
import tempfile

import ledger
from ledger import encoded, parse
from measure import InputError, only, require, text, validate

VERSION = "1.1.0"
FORMATS = (".csv", ".tsv", ".json")


def label(x):
    return (
        isinstance(x, str) and bool(x.strip()) and "\ufffd" not in x and "\x00" not in x
    )


def alias(name):
    require(
        isinstance(name, str) and re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_-]{0,63}", name),
        "expected a short ASCII table ID beginning with a letter",
    )
    return name


def pointer(table, index, header):
    token = header.replace("~", "~0").replace("/", "~1")
    return f"/{table}/{index}/{token}"


def table_rows(blob, ext, spec):
    if ext == ".json":
        require(
            not {"encoding", "delimiter"}.intersection(spec),
            "JSON requires UTF-8 and no delimiter setting",
        )
    rows, lines = ledger.read_rows(blob, ext, spec)
    require(
        isinstance(rows, list) and rows and isinstance(rows[0], dict) and rows[0],
        "expected a nonempty table with named fields",
    )
    headers = list(rows[0])
    require(all(label(h) for h in headers), "blank or damaged header")
    names = set(headers)
    for pos, row in enumerate(rows, 1):
        require(
            isinstance(row, dict) and set(row) == names,
            f"field set changed at record {pos}",
        )
        require(
            all(
                v is None or (isinstance(v, str) and "\x00" not in v)
                for v in row.values()
            ),
            f"expected text, numbers or null at record {pos}",
        )
    return rows, lines, headers


def settings(config):
    plan = parse(config)
    only(plan, "rules sheets", "plan")
    rules = plan.get("rules")
    names = validate(rules)
    require("source" in rules, "declare the source field for physical cell IDs")
    require(
        not {"encoding", "delimiter"}.intersection(rules),
        "declare encoding and delimiter separately in each sheet",
    )
    targets = set(names) - {rules["source"], rules["value"]}
    specs = plan.get("sheets")
    require(isinstance(specs, list) and specs, "list one or more sheets")
    ids = set()
    for spec in specs:
        only(spec, "id bind measures ignore encoding delimiter", "sheet")
        name = alias(spec.get("id"))
        require(name not in ids, "repeated table ID")
        ids.add(name)
    return rules, targets, specs


@dataclass
class Table:
    name: str
    rows: list
    lines: list | None
    columns: list
    bindings: dict
    reasons: dict

    def expand(self, rules):
        """Use the declared measurement order for tie-breaking, even after a column reorder."""
        for i, row in enumerate(self.rows):
            for col, bindings in self.bindings.items():
                item = {}
                for field, origin in bindings.items():
                    if "column" in origin:
                        item[field] = row[origin["column"]]
                    else:
                        item[field] = origin["literal"]
                item[rules["value"]] = row[col]
                item[rules["source"]] = pointer(self.name, i, col)
                yield item


def prepare(spec, targets, ext, raw):
    rows, lines, headers = table_rows(raw, ext, spec)
    common, ignored = spec.get("bind", {}), spec.get("ignore", {})
    require(isinstance(common, dict), "shared bindings must be an object")
    require(
        isinstance(ignored, dict) and all(label(s) for s in ignored.values()),
        "each ignored column needs a reason",
    )
    measures = spec.get("measures")
    require(isinstance(measures, list) and measures, "declare measured columns")
    bindings, reasons, used = {}, {}, set()
    for item in measures:
        only(item, "column bind basis", "measure")
        column, basis = item.get("column"), item.get("basis")
        require(
            label(column) and column not in bindings,
            "blank or repeated measured column",
        )
        require(
            column == text(column), "pad-free measurement headers required for pointers"
        )
        require(label(basis), "give a source for each measurement mapping")
        local = item.get("bind", {})
        require(
            isinstance(local, dict) and common.keys().isdisjoint(local),
            "binding override",
        )
        mapping = {**common, **local}
        require(
            set(mapping) == targets,
            "supply each dimension, metric, unit and optional flag",
        )
        for origin in mapping.values():
            require(
                isinstance(origin, dict) and set(origin) in ({"column"}, {"literal"}),
                "choose a single column or literal",
            )
            if "column" in origin:
                require(label(origin["column"]), "invalid binding column")
                used.add(origin["column"])
            else:
                require(isinstance(origin["literal"], str), "use text for literals")
        bindings[column] = mapping
        reasons[column] = basis
    require(
        used.isdisjoint(ignored) and set(bindings).isdisjoint(used | set(ignored)),
        "a header cannot have multiple roles",
    )
    require(
        set(headers) == used | set(ignored) | set(bindings),
        "unmapped or absent header in " + spec["id"],
    )
    # Derive the physical inventory from headers independently of the expansion loop.
    columns = [h for h in headers if h not in used and h not in ignored]
    return Table(spec["id"], rows, lines, columns, bindings, reasons)


def index_log(entries):
    found = {}
    for number, rec in enumerate(entries, 1):
        require(rec["row"] == number, "journal row out of sequence")
        ref = rec["source"]
        require(ref not in found, "repeated cell in journal at " + ref)
        found[ref] = rec
    return found


def reverse(tables, rules, entries, report):
    """Read back from source coordinates, checking values AND their context."""
    found = index_log(entries)
    cells, summaries, total = [], [], Counter()
    for table in tables:
        tallies = {}
        for col in table.columns:
            tallies[col] = {
                "table": table.name,
                "column": col,
                "basis": table.reasons[col],
                "fields": table.bindings[col],
                "denominator": len(table.rows),
                "states": dict.fromkeys(ledger.STATES, 0),
                "issue_events": Counter(),
                "missing_reasons": Counter(),
                "change_events": Counter(),
            }
        for i, original in enumerate(table.rows):
            for col in table.columns:
                ref = pointer(table.name, i, col)
                require(ref in found, "source cell absent from journal at " + ref)
                rec = found.pop(ref)
                raw = rec["raw"]
                require(
                    raw[rules["source"]] == ref
                    and raw[rules["value"]] == original[col],
                    "cell value mismatch at " + ref,
                )
                for key, origin in table.bindings[col].items():
                    if "literal" in origin:
                        expected = origin["literal"]
                    else:
                        expected = original[origin["column"]]
                    require(
                        raw[key] == expected,
                        "binding mismatch at " + ref + " for " + key,
                    )
                stat = tallies[col]
                state = rec["state"]
                stat["states"][state] += 1
                total[state] += 1
                stat["issue_events"].update(x["code"] for x in rec["issues"])
                stat["missing_reasons"].update(
                    x["reason"] for x in rec["issues"] if x["code"] == "missing_value"
                )
                stat["change_events"].update(x["code"] for x in rec["changes"])
                selected = ref if state == "keep" else None
                if state == "duplicate":
                    anchor = entries[rec["same_as"] - 1]
                    require(anchor["state"] == "keep", "missing representative")
                    selected = anchor["source"]
                cells.append(
                    {
                        "table": table.name,
                        "record": i + 1,
                        "location": table.lines[i] if table.lines else f"/{i}",
                        "column": col,
                        "source": ref,
                        "raw": original[col],
                        "journal_row": rec["row"],
                        "key": rec["key"],
                        "metric": rec["metric"],
                        "target": rec["unit"],
                        "exact": rec["exact"],
                        "display": rec["value"],
                        "state": state,
                        "issues": [x["code"] for x in rec["issues"]],
                        "group": rec.get("group"),
                        "representative": selected,
                    }
                )
        for stat in tallies.values():
            n = stat["denominator"]
            require(sum(stat["states"].values()) == n, "column count mismatch")
            stat["missing_count"] = sum(stat["missing_reasons"].values())
            stat["all_missing"] = stat["missing_count"] == n
            summaries.append(stat)
    require(not found, "unexpected cell in journal")
    require(
        total == Counter(report["actions"]) and len(cells) == report["observations"],
        "physical counts disagree with the long-form report",
    )
    for name in ("issue_events", "change_events", "missing_reasons"):
        combined = Counter()
        for stat in summaries:
            combined.update(stat[name])
        require(combined == Counter(report[name]), "column counts disagree for " + name)
    return cells, summaries


def assemble(config, sources, *, runtime=None):
    """Use explicit {table_id: (extension, bytes)}. The plan supplies no paths."""
    rules, targets, specs = settings(config)
    require(set(sources) == {s["id"] for s in specs}, "wrong set of table IDs")
    files = {"plan.json": config, "audit/code/wide.py": Path(__file__).read_bytes()}
    tables, inventory = [], []
    for idx, spec in enumerate(specs, 1):
        key = spec["id"]
        ext, data = sources[key]
        require(
            ext in FORMATS and isinstance(data, bytes),
            "expected CSV, TSV or JSON bytes",
        )
        path = f"inputs/{idx:03d}{ext}"
        table = prepare(spec, targets, ext, data)
        tables.append(table)
        files[path] = data
        inventory.append(
            {
                "id": key,
                "snapshot": path,
                "rows": len(table.rows),
                "columns": table.columns,
            }
        )
    mapped = encoded([r for t in tables for r in t.expand(rules)])
    audit = ledger.artifacts(mapped, ".json", encoded(rules, pretty=True))
    meta = ledger.manifest(audit)
    if runtime is not None:
        meta["runtime"] = runtime
    files["audit/manifest.json"] = encoded(meta, pretty=True)
    files.update({"audit/" + k: v for k, v in audit.items()})
    entries = [parse(line) for line in audit["ledger.jsonl"].splitlines()]
    report = parse(audit["report.json"])
    cells, columns = reverse(tables, rules, entries, report)
    files["cells.jsonl"] = b"".join(encoded(c) for c in cells)
    files["columns.json"] = encoded(columns, pretty=True)
    summary = {
        "tables": len(tables),
        "rows": sum(len(t.rows) for t in tables),
        "checked_cells": len(cells),
        "actions": report["actions"],
        "has_usable_values": report["has_usable_values"],
        "all_missing_columns": [
            [s["table"], s["column"]] for s in columns if s["all_missing"]
        ],
    }
    envelope = {
        "engine": "measure-ledger-wide",
        "version": VERSION,
        "tables": inventory,
        "summary": summary,
        "files": {k: ledger.digest(data) for k, data in files.items()},
    }
    files["manifest.json"] = encoded(envelope, pretty=True)
    return files, summary


def ordinary(path):
    p = Path(path)
    require(
        not p.is_symlink() and p.resolve() == Path(os.path.abspath(p)),
        "use a local path without links",
    )
    return p


def read_file(path):
    path = ordinary(path)
    require(path.is_file(), "expected a regular input file")
    return path.read_bytes()


def supplied(items):
    result = {}
    for arg in items:
        key, eq, filename = arg.partition("=")
        alias(key)
        require(eq and filename and key not in result, "use unique ID=FILE arguments")
        ext = Path(filename).suffix.lower()
        require(ext in FORMATS, "expected a .csv, .tsv or .json file")
        result[key] = (ext, read_file(filename))
    return result


def inventory(root):
    """Only descend into fixed bundle directories. Never follow manifest paths."""
    names = set()
    areas = ("inputs", "audit", "audit/code")
    for directory in ("", *areas):
        base = ordinary(root / directory)
        require(base.is_dir(), "missing audit directory")
        for child in base.iterdir():
            ordinary(child)
            name = child.relative_to(root).as_posix()
            if child.is_dir():
                require(name in areas, "unexpected subdirectory")
            else:
                require(child.is_file(), "non-file in bundle")
                names.add(name)
    return names


def verify(folder, *, config=None, sources=None):
    root = ordinary(folder)
    names = inventory(root)
    stored = (root / "plan.json").read_bytes()
    if config is not None:
        require(config == stored, "the independent plan differs")
    _, _, specs = settings(stored)
    original = {}
    for i, spec in enumerate(specs, 1):
        stem = f"inputs/{i:03d}"
        exts = [ext for ext in FORMATS if stem + ext in names]
        require(len(exts) == 1, "missing or ambiguous snapshot")
        ext = exts[0]
        original[spec["id"]] = (ext, (root / (stem + ext)).read_bytes())
    if sources is not None:
        require(sources == original, "the independent source set differs")
    # Reproduce the original Python version label when checking on a second host.
    meta = parse((root / "audit/manifest.json").read_bytes())
    require(isinstance(meta, dict), "invalid inner manifest")
    runtime = meta.get("runtime")
    require(
        isinstance(runtime, str) and 0 < len(runtime) < 120, "invalid runtime label"
    )
    expected, summary = assemble(stored, original, runtime=runtime)
    require(set(expected) == names, "missing or additional file in bundle")
    for path, data in expected.items():
        require((root / path).read_bytes() == data, "replay mismatch in " + path)
    return summary


def run(config, sources, dest):
    dest = ordinary(dest)
    require(not dest.exists(), "output exists, choose a new directory")
    files, summary = assemble(config, sources)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as temp:
        stage = Path(temp) / "bundle"
        for name, blob in files.items():
            path = stage / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(blob)
        del files
        checked = verify(stage, config=config, sources=sources)
        require(summary == checked, "inconsistent readback")
        require(not ordinary(dest).exists(), "destination appeared during the run")
        stage.rename(dest)
    return summary


def inspect(sources, options):
    result = []
    for name, (ext, data) in sources.items():
        rows, _, headers = table_rows(data, ext, options)
        result.append(
            {
                "id": name,
                "sha256": ledger.digest(data),
                "rows": len(rows),
                "headers": headers,
                "empty_or_null": {
                    h: sum(v[h] is None or not v[h].strip() for v in rows)
                    for h in headers
                },
            }
        )
    return result


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest="mode", required=True)
    view = sub.add_parser("inspect", help="show shape, headers and storage blanks")
    view.add_argument("tables", nargs="+", metavar="ID=FILE")
    view.add_argument("--encoding")
    view.add_argument("--delimiter", help="use tab for a literal tab")
    build = sub.add_parser("run", help="make a new checked audit directory")
    build.add_argument("plan")
    build.add_argument("directory")
    build.add_argument("tables", nargs="+", metavar="ID=FILE")
    check = sub.add_parser("check", help="replay and optionally compare with originals")
    check.add_argument("directory")
    check.add_argument("--plan")
    check.add_argument("--table", action="append", metavar="ID=FILE")
    args = cli.parse_args(argv)
    try:
        if args.mode == "inspect":
            opts = {}
            if args.encoding is not None:
                opts["encoding"] = args.encoding
            if args.delimiter is not None:
                opts["delimiter"] = "\t" if args.delimiter == "tab" else args.delimiter
            result = inspect(supplied(args.tables), opts)
        elif args.mode == "run":
            result = run(read_file(args.plan), supplied(args.tables), args.directory)
        else:
            result = verify(
                args.directory,
                config=read_file(args.plan) if args.plan else None,
                sources=supplied(args.table) if args.table else None,
            )
        print(json.dumps(result, allow_nan=False))
        return 0
    except (
        OSError,
        KeyError,
        ValueError,
        TypeError,
        csv.Error,
        RuntimeError,
        IndexError,
    ) as e:
        print(
            "Stopped:",
            str(e) if isinstance(e, InputError) else type(e).__name__,
            file=sys.stderr,
        )
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
