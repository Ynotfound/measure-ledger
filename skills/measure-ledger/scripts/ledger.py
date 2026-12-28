"""Offline audit of long-form published tables. Run with --help."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
import hashlib
import io
import json
from pathlib import Path
import platform
import sys
import tempfile

from measure import InputError, VERSION, identity, reconcile, require


def no_repeats(pairs):
    out = {}
    for k, v in pairs:
        require(k not in out, "duplicate key in JSON. Locate both positions with jsonkeys.py on the original file.")
        out[k] = v
    return out


def nonfinite(_):
    raise InputError("nonfinite JSON number")


def parse(data, numbers_as_text=False):
    opts = {"parse_float": str, "parse_int": str} if numbers_as_text else {"parse_float": str}
    return json.loads(
        data.decode("utf-8-sig"), object_pairs_hook=no_repeats, parse_constant=nonfinite, **opts
    )


def encoded(value, *, pretty=False):
    obj = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        allow_nan=False,
        indent=2 if pretty else None,
        separators=None if pretty else (",", ":"),
    )
    return (obj + "\n").encode("utf-8")


def digest(blob):
    return hashlib.sha256(blob).hexdigest()


def read_rows(source, ext, rules):
    if ext == ".json":
        return parse(source, numbers_as_text=True), None
    require(ext in (".csv", ".tsv"), "expected a .csv, .tsv or .json file")
    encoding = rules.get("encoding", "utf-8-sig")
    delimiter = rules.get("delimiter", "\t" if ext == ".tsv" else ",")
    require(
        encoding in ("utf-8-sig", "utf-8", "utf-16", "cp1252", "gb18030"),
        "unsupported source encoding",
    )
    require(delimiter in (",", "\t", ";", "|"), "unsupported delimiter")
    raw = source.decode(encoding, errors="strict")
    require("\x00" not in raw, "unexpected NUL, check encoding")
    reader = csv.reader(io.StringIO(raw, newline=""), delimiter=delimiter, strict=True)
    names = next(reader, [])
    require(
        names
        and len(set(names)) == len(names)
        and all(k.strip() and "\ufffd" not in k for k in names),
        "missing, damaged or duplicate column names",
    )
    start = reader.line_num + 1
    rows, locations = [], []
    for row in reader:
        stop = reader.line_num
        require(len(row) == len(names), f"wrong field count at line {start}")
        rows.append(dict(zip(names, row)))
        locations.append(f"L{start}" if start == stop else f"L{start}-{stop}")
        start = stop + 1
    return rows, locations


STATES = ("keep", "missing", "exclude", "review", "duplicate", "conflict")


def summarize(entries, groups):
    raw_n = len(entries)
    counts = dict.fromkeys(STATES, 0)
    per_metric = defaultdict(lambda: dict.fromkeys(STATES, 0))
    issues = Counter()
    conversions = Counter()
    fields = defaultdict(lambda: {"issue_records": 0, "changed_records": 0, "events": Counter()})
    blanks = Counter()
    need_review = []
    for rec in entries:
        stage = rec["state"]
        counts[stage] += 1
        per_metric[rec["metric"]][stage] += 1
        if stage in ("review", "conflict"):
            need_review.append(rec["row"])
        for cell in rec["raw"]:
            fields[cell]
        for items, label in (
            (rec["issues"], "issue_records"),
            (rec["changes"], "changed_records"),
        ):
            for key in {x["field"] for x in items}:
                fields[key][label] += 1
            for x in items:
                fields[x["field"]]["events"][x["code"]] += 1
        for x in rec["issues"]:
            issues[x["code"]] += 1
            if x["code"] == "missing_value":
                blanks[x["reason"]] += 1
        conversions.update(x["code"] for x in rec["changes"])
    for meta in per_metric.values():
        meta["total"] = sum(meta.values())
    return {
        "observations": raw_n,
        "actions": counts,
        "per_metric": dict(per_metric),
        "fields": dict(fields),
        "issue_events": issues,
        "change_events": conversions,
        "missing_reasons": blanks,
        "review_rows": need_review,
        "duplicate_groups": sum(g["chosen"] is not None for g in groups),
        "conflict_groups": sum(g["chosen"] is None for g in groups),
        "all_missing": sum(blanks.values()) == raw_n,
        "has_usable_values": counts["keep"] > 0,
    }


def project(entries):
    """One row per usable business key. Keep unresolved observations in the journal."""
    out = []
    for x in entries:
        if x["state"] != "keep":
            continue
        fields = ("row", "locator", "key", "metric", "unit", "value", "exact", "source")
        out.append(
            {
                **{k: x[k] for k in fields if k in x},
                "warnings": [i["code"] for i in x["issues"] if i["severity"] == "warn"],
            }
        )
    return out


def crosscheck(entries, groups, output, report, original_rows):
    """Check the saved projection in both directions, independently of the manifest."""
    n = len(original_rows)
    require(
        [x["row"] for x in entries] == list(range(1, n + 1)), "missing or reordered observation"
    )
    require([x["raw"] for x in entries] == original_rows, "source coverage mismatch")
    counts = Counter(x["state"] for x in entries)
    require(report["observations"] == n == sum(report["actions"].values()), "unbalanced report")
    require(
        counts == Counter(report["actions"]) and len(output) == counts["keep"],
        "decision count mismatch",
    )
    require(len({identity(x) for x in output}) == len(output), "duplicate output key")
    require(
        [x["row"] for x in output] == [r["row"] for r in entries if r["state"] == "keep"],
        "source and output do not agree",
    )
    for v in output:
        src = entries[v["row"] - 1]
        require(
            v["value"] is not None and src["state"] == "keep",
            "non-usable value reached the output",
        )
        require(
            all(src[k] == v[k] for k in ("value", "unit", "key", "metric", "exact", "locator")),
            "incorrect projection",
        )
        require(
            all(issue["severity"] == "warn" for issue in src["issues"]),
            "unresolved issue in output",
        )
    linked = set()
    for g in groups:
        members = [entries[i - 1] for i in g["rows"]]
        require(
            len(members) >= 2 and len({identity(x) for x in members}) == 1,
            "inconsistent duplicate identity",
        )
        require(all(x.get("group") == g["group"] for x in members), "bad duplicate reference")
        linked.update(g["rows"])
        equal = len({x["exact"] for x in members}) == 1
        if equal:
            require(
                [x["row"] for x in members if x["state"] == "keep"] == [g["chosen"]],
                "missing representative",
            )
            require(
                all(
                    x["state"] == "duplicate" and x["same_as"] == g["chosen"]
                    for x in members
                    if x["row"] != g["chosen"]
                ),
                "bad duplicate map",
            )
        else:
            require(
                g["chosen"] is None and all(x["state"] == "conflict" for x in members),
                "hidden conflict",
            )
    require(linked == {x["row"] for x in entries if "group" in x}, "missing group")
    require(
        all("group" in x for x in entries if x["state"] in ("duplicate", "conflict")),
        "orphan duplicate",
    )
    require(
        sum(y["total"] for y in report["per_metric"].values()) == n,
        "metric totals do not balance",
    )
    for stage in STATES:
        require(
            sum(z[stage] for z in report["per_metric"].values()) == counts[stage],
            "metric actions do not balance",
        )
    require(
        sum(report["missing_reasons"].values()) == report["issue_events"].get("missing_value", 0),
        "missing reasons do not balance",
    )
    return True


def artifacts(source, ext, policy):
    rules = parse(policy)
    require(isinstance(rules, dict), "rules must be a JSON object")
    rows, locators = read_rows(source, ext, rules)
    entries, groups = reconcile(rows, rules, locators)
    output = project(entries)
    report = summarize(entries, groups)
    crosscheck(entries, groups, output, report, rows)
    files = {
        "source" + ext: source,
        "rules.json": policy,
        "clean.json": encoded(output, pretty=True),
        "ledger.jsonl": b"".join(encoded(i) for i in entries),
        "groups.json": encoded(groups, pretty=True),
        "report.json": encoded(report, pretty=True),
    }
    for name in ("measure.py", "ledger.py"):
        files["code/" + name] = Path(__file__).with_name(name).read_bytes()
    return files


def manifest(files):
    return {
        "engine": "measure-ledger",
        "version": VERSION,
        "dependencies": "Python 3.10+ standard library",
        "runtime": platform.python_implementation() + " " + platform.python_version(),
        "randomness": False,
        "files": {n: digest(b) for n, b in files.items()},
    }


def verify(folder, *, table=None, rules=None):
    """Use this installed checker. Do not execute code provided by an audit folder."""
    root = Path(folder)
    info = parse((root / "manifest.json").read_bytes())
    require(isinstance(info, dict) and info.get("version") == VERSION, "different ledger version")
    sources = [ext for ext in (".csv", ".tsv", ".json") if (root / ("source" + ext)).is_file()]
    require(len(sources) == 1, "missing or ambiguous snapshot")
    ext = sources[0]
    captured = (root / ("source" + ext)).read_bytes()
    policy = (root / "rules.json").read_bytes()
    if table is not None:
        require(captured == Path(table).read_bytes(), "table does not match the supplied source")
    if rules is not None:
        require(policy == Path(rules).read_bytes(), "rules do not match the supplied policy")
    expected = artifacts(captured, ext, policy)
    current = manifest(expected)
    require(
        set(current) == set(info)
        and isinstance(info.get("runtime"), str)
        and all(info[k] == current[k] for k in current if k != "runtime"),
        "manifest or input changed",
    )
    for name, data in expected.items():
        require((root / name).read_bytes() == data, "replay mismatch in " + name)
    records = [parse(row) for row in (root / "ledger.jsonl").read_bytes().splitlines()]
    report = parse((root / "report.json").read_bytes())
    original, _ = read_rows(expected["source" + ext], ext, parse(expected["rules.json"]))
    crosscheck(
        records, parse(expected["groups.json"]), parse(expected["clean.json"]), report, original
    )
    return report


def run(source, rules, dest):
    src, cfg, dest = Path(source), Path(rules), Path(dest)
    require(not dest.exists() and not dest.is_symlink(), "output exists, choose a new directory")
    data = artifacts(src.read_bytes(), src.suffix.lower(), cfg.read_bytes())
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        stage = Path(tmp) / "bundle"
        (stage / "code").mkdir(parents=True)
        for name, blob in data.items():
            (stage / name).write_bytes(blob)
        (stage / "manifest.json").write_bytes(encoded(manifest(data), pretty=True))
        report = verify(stage)
        require(
            not dest.exists() and not dest.is_symlink(), "destination appeared during the run"
        )
        stage.rename(dest)
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="mode", required=True)
    build = sub.add_parser("run", help="apply a dictionary to a table and audit it")
    for arg in ("table", "rules", "directory"):
        build.add_argument(arg, type=Path)
    audit = sub.add_parser("check", help="replay a previously produced audit")
    audit.add_argument("directory", type=Path)
    audit.add_argument(
        "--table", type=Path, help="compare against an independent copy of the source"
    )
    audit.add_argument(
        "--rules", type=Path, help="compare against an independent copy of the policy"
    )
    args = parser.parse_args(argv)
    try:
        r = (
            run(args.table, args.rules, args.directory)
            if args.mode == "run"
            else verify(args.directory, table=args.table, rules=args.rules)
        )
    except (OSError, KeyError, ValueError, TypeError, csv.Error, RecursionError, IndexError) as e:
        msg = str(e) if isinstance(e, InputError) else type(e).__name__
        print("Stopped:", msg, file=sys.stderr)
        return 2
    print(
        json.dumps(
            {
                "reconciled": True,
                "observations": r["observations"],
                "actions": r["actions"],
                "review_rows": r["review_rows"],
                "has_usable_values": r["has_usable_values"],
            }
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
