"""Join Audit command line. All work is local and results are non-destructive."""
import argparse
import csv
import json
from pathlib import Path
import sqlite3
import sys

from audit import analyze
from contrast_report import artifacts
from reconcile import reconcile, validate_reconciliation
from plan import validate
from publish import report
from tables import digest, encode, profile, read_json, require, snapshot, table_names

HERE = Path(__file__).resolve().parent
VERSION = "1.1.0"


def roles(p):
    if p.get("mode") == "reconcile":
        return ("left", "right")
    return ("data", "lookup") if "lookup" in p else ("data",)


def source_files():
    return {f"code/{k}": (HERE / k).read_bytes() for k in
            ("study.py", "tables.py", "plan.py", "audit.py", "publish.py", "claims.py",
             "reconcile.py", "contrast_report.py")}


def read_plan(path):
    p = read_json(path)
    if isinstance(p, dict) and p.get("mode") == "reconcile":
        validate_reconciliation(p)
    else:
        validate(p)
    return p


def extract(path, p):
    inputs = {}
    for name in roles(p):
        if name in p:
            block = p[name]
            file = Path(block["path"])
            require(not str(file).startswith(("//", "\\\\")), "use local files")
            inputs[name] = snapshot(Path(path).parent/file, block.get("table"))
    return inputs


def evidence(p, inputs):
    files = {"plan.json": encode(p).encode()}
    for k, v in inputs.items():
        files[k+".json"] = encode(v).encode()
    return files


def write(folder, files):
    for name, data in files.items():
        dst = folder/name
        require(not dst.parent.is_symlink(), "refusing symlink output")
        dst.parent.mkdir(parents=True, exist_ok=True)
        with dst.open("xb") as f:
            f.write(data)


def hashes(files):
    return {name: digest(blob) for name, blob in files.items()}


def locate(groups, inputs):
    """One line per physical observation, including duplicates and missing keys."""
    for group in groups:
        for side in ("left", "right"):
            for record in group[side]:
                loc = inputs[side]["locators"][record - 1]
                yield encode(dict(group=group["id"], state=group["state"],
                                  side=side, record=record, **loc))


def outputs(p, inputs):
    if p.get("mode") == "reconcile":
        summary, groups = reconcile(p, inputs)
        files = artifacts(p, summary, groups, VERSION)
        files["locators.jsonl"] = "".join(locate(groups, inputs))
        return summary, {k: v.encode() for k, v in files.items()}
    summary, log, buckets = analyze(p, inputs)
    files = report(p, summary, log, buckets)
    files["summary.json"] = encode(summary)
    files["rows.jsonl"] = "".join(map(encode, log))
    files["mapping.json"] = encode(buckets)
    files["run.json"] = encode(dict(version=VERSION, python="3.10+",
        order=["snapshot", "structure", "conversion", "summaries", "render"],
        inputs={k: dict(rows=len(v["rows"]), sha256=v["content_sha256"]) for k, v in inputs.items()},
        accounting={k: [m["kept"], m["held"]] for k, m in summary["metrics"].items()}))
    return summary, {k: v.encode() for k, v in files.items()}


def run(p, inputs, folder):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=False)
    first = {**evidence(p, inputs), **source_files()}
    write(folder, first)
    write(folder, {"checkpoint.json": encode(hashes(first)).encode()})
    summary, files = outputs(p, inputs)
    write(folder, files)
    full = {**first, **files, "checkpoint.json": encode(hashes(first)).encode()}
    write(folder, {"manifest.json": encode(hashes(full)).encode()})
    if p.get("mode") == "reconcile":
        return {k: summary[k] for k in ("status", "comparison", "groups", "exact", "within_tolerance",
                                        "changed", "change_counts", "unpaired_for_review", "unresolved_pair_cells")}
    return dict(status=summary["status"], total=summary["total"], kept_any=summary["kept_any"],
                metrics={k: dict(kept=m["kept"], held=m["held"], changes=len(m["changes"]))
                         for k, m in summary["metrics"].items()})


def _check(folder, name, expected):
    path = folder/name
    require(path.is_file() and not path.is_symlink() and path.resolve().parent ==
            (folder / Path(name).parent).absolute(), f"absent or indirect file {name}")
    require(path.read_bytes() == expected, f"changed file {name}")


def checkpoint(folder):
    folder = Path(folder).resolve()
    p = read_plan(folder/"plan.json")
    inputs = {k: read_json(folder/(k+".json")) for k in roles(p)}
    first = {**evidence(p, inputs), **source_files()}
    for name, data in first.items():
        _check(folder, name, data)
    mark = encode(hashes(first)).encode()
    _check(folder, "checkpoint.json", mark)
    return p, inputs, {**first, "checkpoint.json": mark}


def verify(folder, original=None):
    folder = Path(folder).resolve()
    p, inputs, first = checkpoint(folder)
    if original is not None:
        fresh = read_plan(original)
        require(encode(fresh) == encode(p), "source plan changed")
        require(encode(extract(original, fresh)) == encode(inputs), "source snapshot changed")
    _, files = outputs(p, inputs)
    for name, data in files.items():
        _check(folder, name, data)
    _check(folder, "manifest.json", encode(hashes({**first, **files})).encode())
    return dict(recomputed=True, compared_with_sources=original is not None,
                verified_files=len(first) + len(files) + 1)


def main(args=None):
    ap = argparse.ArgumentParser(description=__doc__)
    cmds = ap.add_subparsers(dest="action", required=True)
    a = cmds.add_parser("inspect", help="show column counts or list database tables")
    a.add_argument("file", type=Path)
    a.add_argument("--table")
    a = cmds.add_parser("run", help="compute a fresh report in a new directory")
    a.add_argument("plan", type=Path)
    a.add_argument("folder", type=Path)
    a = cmds.add_parser("verify", help="recompute every managed output and compare its bytes")
    a.add_argument("folder", type=Path)
    a.add_argument("--original", type=Path, help="also compare the plan and original sources")
    a = cmds.add_parser("rebuild", help="recover outputs from a valid checkpoint in a new directory")
    a.add_argument("folder", type=Path)
    a.add_argument("new", type=Path)
    a = cmds.add_parser("reconcile-demo", help="compare the two synthetic instrument exports")
    a.add_argument("folder", type=Path)
    a = cmds.add_parser("demo", help="run and verify the synthetic meter example")
    a.add_argument("folder", type=Path)
    ns = ap.parse_args(args)
    try:
        if ns.action == "inspect":
            if ns.table is None and ns.file.suffix.lower() not in (".csv", ".tsv"):
                result = {"tables": table_names(ns.file)}
            else:
                result = profile(snapshot(ns.file, ns.table))
        elif ns.action in ("run", "demo", "reconcile-demo"):
            sample = "contrast.json" if ns.action == "reconcile-demo" else "plan.json"
            plan = ns.plan if ns.action == "run" else HERE.parent/"assets"/sample
            p = read_plan(plan)
            result = run(p, extract(plan, p), ns.folder)
            if ns.action != "run":
                result.update(verify(ns.folder, plan))
        elif ns.action == "rebuild":
            p, inputs, _ = checkpoint(ns.folder)
            result = run(p, inputs, ns.new)
        else:
            result = verify(ns.folder, ns.original)
    except (ValueError, OSError, KeyError, TypeError, OverflowError, ArithmeticError,
            csv.Error, sqlite3.Error, RecursionError) as exc:
        print(json.dumps({"error": type(exc).__name__, "detail": str(exc)}), file=sys.stderr)
        return 2
    print(json.dumps(result, allow_nan=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
