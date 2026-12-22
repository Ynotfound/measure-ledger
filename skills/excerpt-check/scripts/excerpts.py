"""Offline command line. A valid run can still have unresolved measurements."""
from __future__ import annotations

import argparse
import csv
import io
import json
from pathlib import Path
import sys
import tempfile

from ex_audit import audit
from ex_io import inspect, require, sha
from ex_page import render

EXAMPLE = Path(__file__).resolve().parents[1] / "assets" / "plan.json"
FIELDS = ("value", "delta", "low", "high", "bound")


def serialize(obj, *, pretty=False):
    return json.dumps(obj, ensure_ascii=False, allow_nan=False, sort_keys=True,
                      indent=2 if pretty else None) + "\n"


def guarded(s):
    # Preserve the original and all ambiguity in JSON. This view is for import.
    if s.lstrip().startswith(("=", "+", "-", "@", "＝", "＋", "－", "＠")) or s[:1] in ("\t", "\n", "\r"):
        return "'" + s
    return s


def sheet(result):
    context = result["report"]["identity"]
    fp = io.StringIO(newline="")
    out = csv.writer(fp, lineterminator="\r\n")
    out.writerow(["ref", "group", "id", *["key." + c for c in context], "unit", "evidence",
                  "kind", *FIELDS, *[c + "_exact" for c in FIELDS]])
    for item in result["measurements"]:
        r = item["reading"]
        out.writerow([item["ref"], item["group"], guarded(item["id"]),
                      *[guarded(item["identity"][c]) for c in context], guarded(item["unit"]),
                      item["source"]["status"], r["kind"], *[r["display"].get(c, "") for c in FIELDS],
                      *["q:" + r["exact"][c] if c in r["exact"] else "" for c in FIELDS]])
    return fp.getvalue()


def blocks(result):
    for k in ("report", "measurements", "review", "groups", "anchors"):
        yield k + ".json", serialize(result[k], pretty=True).encode()
    for k in ("ledger", "changes"):
        yield k + ".jsonl", "".join(serialize(x) for x in result[k]).encode()
    yield "measurements.csv", sheet(result).encode("utf-8-sig")
    yield "report.html", render(result).encode()


def build(plan, destination):
    dest = Path(destination)
    require(not dest.exists() and not dest.is_symlink(), "choose a new output directory")
    result = audit(plan)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        scratch = Path(tmp) / "result"
        scratch.mkdir()
        hashes = {}
        for name, data in blocks(result):
            hashes[name] = sha(data)
            (scratch / name).write_bytes(data)
        (scratch / "files.json").write_bytes(serialize(hashes, pretty=True).encode())
        require(not dest.exists() and not dest.is_symlink(), "destination exists")
        scratch.rename(dest)
    return result["report"]


def check(plan, destination):
    """Compare against a fresh calculation, not a possibly edited checksum file."""
    dest = Path(destination)
    require(dest.is_dir() and not dest.is_symlink(), "expected result directory")
    result = audit(plan)
    changed = []
    hashes = {}

    def compare(name, data):
        path = dest / name
        if (path.is_symlink() or not path.is_file() or path.stat().st_size != len(data)
                or path.read_bytes() != data):
            changed.append(name)

    for name, data in blocks(result):
        hashes[name] = sha(data)
        compare(name, data)
    compare("files.json", serialize(hashes, pretty=True).encode())
    extra = set(p.name for p in dest.iterdir()) - set(hashes) - {"files.json"}
    require(not changed and not extra, f"outputs differ: {sorted(changed)}. Extra files: {len(extra)}")
    return result["report"]


def summary(report):
    return {k: report[k] for k in ("case_id", "status", "rows", "kept", "review", "copies",
                                   "source_backed", "different_readings")}


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    subs = cli.add_subparsers(dest="action", required=True)
    scan = subs.add_parser("inspect", help="show file counts and labels without sample values")
    scan.add_argument("table")
    scan.add_argument("--encoding", default="utf-8-sig", choices=["utf-8-sig", "utf-16", "gb18030"])
    for action in ("demo", "run", "verify"):
        p = subs.add_parser(action)
        if action != "demo":
            p.add_argument("plan")
        p.add_argument("output")
        p.add_argument("--strict", action="store_true", help="exit 3 for incomplete evidence")
    args = cli.parse_args(argv)
    try:
        if args.action == "inspect":
            print(serialize(inspect(args.table, args.encoding), pretty=True), end="")
            return 0
        plan = EXAMPLE if args.action == "demo" else args.plan
        if args.action == "verify":
            report = check(plan, args.output)
        else:
            report = build(plan, args.output)
        print(serialize({"action": args.action, **summary(report)}), end="")
        if args.strict and report["status"] != "complete":
            return 3
        return 0
    except (ValueError, OSError, csv.Error, RecursionError) as e:
        print("excerpt-check:", str(e)[:450], file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
