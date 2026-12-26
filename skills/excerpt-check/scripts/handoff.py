"""Confirm a final, renamed measurement array against the original plan."""
from __future__ import annotations

import argparse
import csv
import json
import re
from fractions import Fraction
from pathlib import Path
import sys

from ex_audit import audit
from ex_io import MAX_BYTES, decode, loads, read_bytes, require, shape, text


SLOTS = ("value", "delta", "low", "high", "bound")


def locate(doc, path):
    require(type(path) is list and path, "name the array with an explicit path")
    for part in path:
        if isinstance(part, str) and isinstance(doc, dict) and part in doc:
            doc = doc[part]
        elif type(part) is int and isinstance(doc, list) and 0 <= part < len(doc):
            doc = doc[part]
        else:
            raise ValueError("array path not found")
    require(isinstance(doc, list), "path must lead to an array")
    return doc


def citation(audited, row):
    """Small locators safe to move between JSON formats, without a quotation."""
    item = {"file": row["file"], "record": str(row["record"])}
    if row["lines"]:
        item["lines"] = list(map(str, row["lines"]))
    tag = row["source"].get("anchor")
    if tag:
        src = audited["anchors"][tag]
        item["anchor"] = tag
        item["original"] = {"file": src["file"], "line": str(src["line"])}
        if "column" in src:
            item["original"].update(column=src["column"], lines=list(map(str, src["lines"])),
                                    header_lines=list(map(str, src["header_lines"])),
                                    unit_column=src["unit_column"])
        if "span" in src:
            item["original"]["span"] = list(map(str, src["span"]))
    return item


def mapped_rows(audited, adapter):
    """Return only declared columns, preserving input order and every selected ID."""
    report = audited["report"]
    shape(adapter, ["path", "mode", "scope", "columns"], ["required"])
    path = adapter["path"]
    require(type(path) is list and path and all(type(a) is str or (type(a) is int and a >= 0)
                                               for a in path), "need a valid array path")
    mode = adapter["mode"]
    require(mode in ("exact", "display"), "choose exact or display")
    scope = adapter["scope"]
    require(scope in ("keep", "all"), "choose keep or all")
    mapping = adapter["columns"]
    identity = ["key." + k for k in report["identity"]]
    base = ["id", "unit", "kind"] + (["status"] if scope == "all" else [])
    shape(mapping, base, ["status", "representative", "evidence", "ref", "rules", "issues",
                          "citation", *SLOTS, *identity])
    require(len({text(v, "column") for v in mapping.values()}) == len(mapping), "column reuse")
    want = {}
    for r in audited["ledger"]:
        if scope == "keep" and r["status"] != "keep":
            continue
        i = r["mapped"].get("id")
        require(i and i not in want, "selected source IDs must be present and unique")
        c = r["conversion"] if r["status"] == "keep" else None
        target = {"id": i, "status": r["status"], "representative": r["representative"],
                  "evidence": r["source"]["status"], "unit": c["target"] if c else None,
                  "kind": c["result"]["kind"] if c else None, "ref": r["ref"],
                  "issues": r["issues"], "rules": r["rules"]}
        if "citation" in mapping:
            target["citation"] = citation(audited, r)
        target.update({k: r["mapped"].get(k[4:]) for k in identity})
        facts = c["result"][mode] if c else {}
        require(set(facts) <= mapping.keys(), f"missing numeric components at {r['ref']}")
        target.update(facts)
        want[i] = {label: target.get(slot) for slot, label in mapping.items()}
    return want


def reconcile(audited, doc, adapter):
    """Check only declared fields and all numeric components of every accepted item."""
    report = audited["report"]
    require(type(doc) is dict and doc.get("case_id") == report["case_id"], "wrong case_id")
    want = mapped_rows(audited, adapter)
    required = adapter.get("required", [])
    require(isinstance(required, list) and all(isinstance(k, str) and k in doc for k in required),
            "missing required top-level field")
    mapping = adapter["columns"]
    records = locate(doc, adapter["path"])
    require(len(records) == len(want), "unexpected row count")
    seen = set()
    for n, item in enumerate(records, 1):
        require(type(item) is dict and all(k in item for k in mapping.values()),
                f"row {n} lacks mapped columns")
        i = item[mapping["id"]]
        require(isinstance(i, str) and i in want and i not in seen, f"unexpected ID at row {n}")
        seen.add(i)
        for slot, label in mapping.items():
            actual, expected = item[label], want[i][label]
            if slot in SLOTS and expected is not None:
                try:
                    # The product of a scale and a measurement may have more digits
                    # than either input. Limit the length and exponent before conversion.
                    ok = isinstance(actual, str) and 0 < len(actual) <= 1500 and re.fullmatch(
                        r"[+-]?(?:[0-9]+/[1-9][0-9]*|(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)(?:[eE][+-]?[0-9]{1,3})?)",
                        actual)
                    same = bool(ok) and Fraction(actual) == Fraction(expected)
                except ValueError:
                    same = False
            else:
                same = expected == actual
            require(same, f"row {n} field {slot} differs from audit")
    return len(seen)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("plan", "answer", "mapping"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--export-rows", action="store_true",
                        help="write an intermediate array to a new file, without creating an answer")
    args = parser.parse_args(argv)
    try:
        mapping = loads(decode(read_bytes(args.mapping), "utf-8-sig"))
        if args.export_rows:
            data = list(mapped_rows(audit(args.plan), mapping).values())
            content = json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
            require(len(content.encode("utf-8")) <= MAX_BYTES, "array exceeds the handoff file limit")
            with args.answer.open("x", encoding="utf-8", newline="\n") as f:
                f.write(content)
            print(f"Prepared {len(data)} rows. Embed under the specified path, then check the final file.")
            return 0
        doc = loads(decode(read_bytes(args.answer), "utf-8-sig"), cells=True)
        n = reconcile(audit(args.plan), doc, mapping)
    except (ValueError, OSError, csv.Error, RecursionError) as e:
        print("handoff:", str(e)[:450], file=sys.stderr)
        return 2
    print(f"Matched {n} rows using {mapping['mode']} values. Only mapped fields were checked.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
