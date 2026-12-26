#!/usr/bin/env python3
"""Inspect a table, run a prespecified design or verify a previous run."""

import argparse
import csv
import zipfile
import json
from pathlib import Path
import platform
import sqlite3
import sys

from ua_io import canonical, loads, sha, snapshot, inspect, table_bytes, hashfile, need

SCRIPTS = Path(__file__).resolve().parent
DEMO = SCRIPTS.parent / "assets" / "calibration.json"


def pretty(obj):
    return (json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")


def read_plan(path):
    plan = loads(path.read_text(encoding="utf-8-sig"))
    need(
        isinstance(plan, dict) and isinstance(plan.get("source"), dict),
        "Expected a plan with a source object",
    )
    source = plan["source"]
    need(isinstance(source.get("path"), str) and source["path"], "A path is required")
    src = snapshot(path.parent / source["path"], table=source.get("table"), sheet=source.get("sheet"))
    return plan, src


def tables(data):
    decisions, units, clean = [], [], []
    for ep in data["outcomes"]:
        for r in ep["decisions"]:
            decisions.append(
                [
                    ep["field"],
                    r["at"],
                    r["group"],
                    canonical(r["unit_id"]),
                    r["raw"],
                    r["source_unit"],
                    r["factor"],
                    r["value"],
                    ep["unit"],
                    r["reason"],
                    r["copy_of"],
                ]
            )
        for g, items in ep["units"].items():
            for u in items:
                base = [ep["field"], g, canonical(u["id"]), u["value"], ep["unit"]]
                audit = [u["n_readings"], canonical(u["sources"]), int(u["outlier"])]
                units.append(base + audit + [int(u["included"]), int(not ep["blocks"])])
                if u["included"]:
                    clean.append(base + audit + [int(not ep["blocks"])])
    head = [
        "field",
        "group",
        "unit_id",
        "value",
        "unit",
        "n_readings",
        "source_records",
        "outside_fences",
    ]
    return {
        "decisions.csv": table_bytes(
            [
                "field",
                "record",
                "group",
                "unit_id",
                "raw",
                "source_unit",
                "factor",
                "converted",
                "unit",
                "decision",
                "copy_of",
            ],
            decisions,
        ),
        "units.csv": table_bytes(head + ["included", "data_checks_passed"], units),
        "clean.csv": table_bytes(head + ["data_checks_passed"], clean),
    }


def build(path):
    import numpy as np
    import scipy
    from ua_stats import analyze
    from ua_view import figure, report

    plan, src = read_plan(path)
    data = analyze(src, plan)
    drawings = [figure(ep, data["confidence"], plan["design"] == "paired") for ep in data["outcomes"]]
    files = {
        "analysis.json": pretty(data),
        "raw.json": pretty(src),
        "plan.json": pretty(plan),
        "report.html": report(data, drawings).encode("utf8"),
        **tables(data),
    }
    for index, fig in enumerate(drawings, 1):
        files[f"figure-{index:02d}.svg"] = fig.encode("utf8")
    if "sql" in src["meta"]:
        files["query.sql"] = (src["meta"]["sql"] + ";\n").encode("utf8")
    for name in ["units.py", "ua_io.py", "ua_design.py", "ua_stats.py", "ua_view.py"]:
        files["code/" + name] = (SCRIPTS / name).read_bytes()
    env = dict(
        python=platform.python_version(),
        system=platform.system(),
        sqlite=sqlite3.sqlite_version,
        numpy=np.__version__,
        scipy=scipy.__version__,
    )
    if "openpyxl" in src["meta"]:
        env["openpyxl"] = src["meta"]["openpyxl"]
    log = dict(
        case_id=data["case_id"],
        status=data["status"],
        versions=env,
        seed=data["seed"],
        input_sha256=src["sha256"],
        plan_sha256=sha(files["plan.json"]),
        operations=[
            "snapshot",
            "validate",
            "select",
            "classify",
            "convert",
            "aggregate",
            "match",
            "diagnose",
            "estimate",
            "adjust",
            "render",
        ],
        counts=[
            dict(field=ep["field"], counts=ep["counts"], blocks=ep["blocks"], warnings=ep["warnings"])
            for ep in data["outcomes"]
        ],
        artifacts={k: {"bytes": len(v), "sha256": sha(v)} for k, v in sorted(files.items())},
    )
    files["manifest.json"] = pretty(log)
    return data, files


def save(folder, files):
    need(
        not folder.exists() and not folder.is_symlink(), "Output already exists. Use a new directory."
    )
    folder.mkdir(parents=True, exist_ok=False)
    # The manifest is the completion marker. A failed write never creates a valid manifest.
    for name, content in files.items():
        target = folder / name
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as f:
            f.write(content)
        need(hashfile(target) == sha(content), "Write mismatch for " + name)


def check(folder, files):
    need(folder.is_dir() and not folder.is_symlink(), "Provide a prior result directory")
    entries = list(folder.rglob("*"))
    need(not any(p.is_symlink() for p in entries), "Unexpected symlink in output")
    fileset = {p.relative_to(folder).as_posix() for p in entries if p.is_file()}
    need(fileset == set(files), "Output file list changed")
    bad = [k for k, v in files.items() if hashfile(folder / k) != sha(v)]
    need(not bad, "Replay mismatch. Check inputs, code, versions and output files: " + ", ".join(bad))


def run(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    look = sub.add_parser("inspect", help="Show fields, types and counts without printing records")
    look.add_argument("file", type=Path)
    look.add_argument("--table")
    look.add_argument("--sheet")
    for command in ["run", "demo", "verify"]:
        p = sub.add_parser(command)
        if command != "demo":
            p.add_argument("plan", type=Path)
        p.add_argument("out", type=Path)
    args = parser.parse_args(argv)
    if args.command == "inspect":
        return inspect(args.file, table=args.table, sheet=args.sheet)
    if args.command != "verify":
        need(not args.out.exists() and not args.out.is_symlink(), "Use a new output directory")
    data, files = build(DEMO if args.command == "demo" else args.plan)
    if args.command == "verify":
        check(args.out, files)
    else:
        save(args.out, files)
    return dict(
        case_id=data["case_id"],
        status=data["status"],
        files=len(files),
        replay_verified=args.command == "verify",
        summary=[
            dict(
                field=ep["field"],
                counts=ep["counts"],
                blocks=ep["blocks"],
                warnings=ep["warnings"],
                n={g: info["n"] for g, info in ep["summary"].items()},
            )
            for ep in data["outcomes"]
        ],
    )


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    try:
        result = run()
        print(canonical(result))
        return 3 if result.get("status") == "partial" else 0
    except (
        ImportError,
        OSError,
        ValueError,
        TypeError,
        KeyError,
        ArithmeticError,
        sqlite3.Error,
        csv.Error,
        zipfile.BadZipFile,
    ) as exc:
        print(canonical(dict(status="failed", error=type(exc).__name__, reason=str(exc))))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
