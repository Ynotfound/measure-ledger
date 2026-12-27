"""Review rule changes on fixed extracts and audit membership in a query export."""
from __future__ import annotations

import argparse
from collections import Counter
import csv
import json
from pathlib import Path
import re
import sys

from ex_audit import audit
from scope_keys import stress
from ex_io import MAX_ROWS, decode, loads, read_bytes, require, rows, sha


def pair_count(n):
    return n * (n - 1) // 2


def relations(old, new, resolved=False):
    """Compare partitions by intersection counts, with one singleton per unknown."""
    def block(row):
        if row["group"] is None or (resolved and row["status"] == "review"):
            return ("single", row["ref"])
        return ("group", row["group"])

    cells = {k: (block(old[k]), block(new[k])) for k in old}
    left = Counter(a for a, _ in cells.values())
    right = Counter(b for _, b in cells.values())
    grid = Counter(cells.values())
    static = sum(map(pair_count, grid.values()))
    lost = sum(map(pair_count, left.values())) - static
    gained = sum(map(pair_count, right.values())) - static
    moves = {}
    for key, (before, after) in cells.items():
        share = grid[before, after]
        moves[key] = {"lost": left[before] - share, "gained": right[after] - share}
    require(sum(x["lost"] for x in moves.values()) == 2 * lost, "lost pair check")
    require(sum(x["gained"] for x in moves.values()) == 2 * gained, "gained pair check")
    return {"unchanged": static, "lost": lost, "gained": gained}, moves


def read_run(path):
    a = audit(path)
    report = a["report"]
    deps = report["inputs"].copy()
    fingerprint = deps.pop(report["plan"])
    raw = read_bytes(path)
    require(sha(raw) == fingerprint["sha256"], "plan changed while auditing")
    config = loads(decode(raw, "utf-8-sig"))
    index = {(r["file"], r["record"]): r for r in a["ledger"]}
    require(len(index) == report["rows"], "a physical source row was used twice")
    meta = {k: report[k] for k in ("plan", "case_id", "status", "rows", "kept", "copies",
                                    "review", "groups", "identity", "source_backed")}
    meta["plan_sha256"] = fingerprint["sha256"]
    return meta, deps, config, index


def changes(old, new, at=()):
    """Record unambiguous config paths as arrays. Arrays retain their order."""
    if type(old) is dict and type(new) is dict:
        for key in sorted(old.keys() | new.keys()):
            here = at + (key,)
            if key not in old:
                yield {"path": list(here), "operation": "add", "after": new[key]}
            elif key not in new:
                yield {"path": list(here), "operation": "remove", "before": old[key]}
            else:
                yield from changes(old[key], new[key], here)
    elif type(old) is not type(new) or old != new:
        yield {"path": list(at), "operation": "replace", "before": old, "after": new}


def view(row, fields):
    conv = row["conversion"]
    mapped = row["mapped"]
    return {
        "ref": row["ref"], "id": mapped.get("id"), "group": row["group"],
        "identity": {key: mapped.get(key) for key in fields},
        "status": row["status"], "representative": row["representative"],
        "issues": sorted(row["issues"]), "source": row["source"],
        "unit": conv["target"] if conv else None, "reading": conv["result"] if conv else None,
    }


def decision_trace(before, after, a, b, logical, accepted):
    details = []
    transitions, signals = Counter(), Counter()
    reasons = ("columns", "mapped", "numbers", "conversion", "source")
    for file, record in sorted(before):
        key = file, record
        x, y = before[key], after[key]
        require(x["raw"] == y["raw"] and x["lines"] == y["lines"],
                "record contents changed")
        first, last = view(x, a["identity"]), view(y, b["identity"])
        transitions[first["status"] + "->" + last["status"]] += 1
        edits = [k for k in reasons if x[k] != y[k]]
        if first["identity"] != last["identity"]:
            edits.append("identity")
        decisions = [k for k in ("status", "representative", "issues") if first[k] != last[k]]
        membership = bool(any(logical[key].values()) or any(accepted[key].values()))
        if not (edits or decisions or membership):
            continue
        tags = []
        if edits:
            tags.append("row_interpretation")
        if decisions and not edits:
            tags.append("decision_without_local_edit")
        if membership:
            tags.append("peers_changed")
        if first["status"] == "keep" and last["status"] != "keep":
            tags.append("removed_from_selection")
        if first["status"] != "keep" and last["status"] == "keep":
            tags.append("added_to_selection")
        if first["status"] == last["status"] == "keep" and (
                first["unit"] != last["unit"] or first["reading"] != last["reading"]):
            tags.append("retained_reading_changed")
        if accepted[key]["gained"] and last["source"]["status"] != "matched":
            tags.append("new_copy_link_without_source_match")
        signals.update(tags)
        details.append({
            "file": file, "record": record, "lines": x["lines"],
            "before": first, "after": last, "edits": edits, "decisions": decisions,
            "peers": logical[key], "accepted_peers": accepted[key], "signals": tags,
        })
    return {"affected": len(details), "transitions": dict(transitions),
            "signals": dict(signals), "details": details}


def verify_export(index, path):
    """Audit multiplicity and exact identifiers. The query may return more columns."""
    raw = read_bytes(path)
    text = decode(raw, "utf-8-sig")
    if path.suffix.lower() in (".csv", ".tsv"):
        header = next(csv.reader(text.splitlines(keepends=True), strict=True,
                                 delimiter="," if path.suffix.lower() == ".csv" else "\t"), [])
        require({"file", "record", "id"} <= set(header), "need file, record and id in export")
    seen = Counter()
    hits = set()
    errors = []
    for i, lines, r in rows(path.name, text):
        require(i <= MAX_ROWS, "export exceeds row limit")
        require({"file", "record", "id"} <= r.keys(), "need file, record and id in export")
        n = r["record"]
        require(type(r["file"]) is str and r["file"] and isinstance(n, str)
                and re.fullmatch("[1-9][0-9]{0,5}", n) and type(r["id"]) is str and r["id"],
                f"invalid file, positive record number or literal string id at export record {i}")
        key = r["file"], int(n)
        seen[key] += 1
        issues = []
        if seen[key] > 1:
            issues.append("duplicate_location")
        expected = index.get(key)
        if expected is None:
            issues.append("unknown_location")
        else:
            if expected["status"] != "keep":
                issues.append("excluded_" + expected["status"])
            if expected["mapped"].get("id") != r["id"]:
                issues.append("id_mismatch")
            if expected["status"] == "keep" and expected["mapped"]["id"] == r["id"]:
                hits.add(key)
        if issues:
            errors.append({"export_record": i, "lines": lines, "file": key[0], "record": key[1],
                           "id": r["id"], "issues": issues,
                           "expected_id": None if expected is None else expected["mapped"].get("id")})
    missing = [{"file": k[0], "record": k[1], "id": index[k]["mapped"]["id"]}
               for k in sorted(index) if index[k]["status"] == "keep" and k not in hits]
    return {"ok": not (errors or missing), "file": path.name, "sha256": sha(raw),
            "records": sum(seen.values()), "located": len(hits), "missing": missing,
            "errors": errors}


def compare(before, after, export=None):
    a, deps, cfg, old = read_run(Path(before))
    b, other, cfg2, new = read_run(Path(after))
    require(a["case_id"] == b["case_id"], "cannot compare different cases")
    require(deps == other, "keep input files, evidence and encodings fixed")
    require(old.keys() == new.keys(), "physical inventory changed")
    structural, logical = relations(old, new)
    active, accepted = relations(old, new, resolved=True)
    trace = decision_trace(old, new, a, b, logical, accepted)
    projection = [{"file": f, "record": n, "id": r["mapped"]["id"]}
                  for (f, n), r in sorted(new.items()) if r["status"] == "keep"]
    require(len(projection) == b["kept"], "keep count disagreement")
    return {"version": 1, "before": a, "after": b, "source_manifest": deps,
            "rule_edits": list(changes(cfg, cfg2)), "identity_pairs": structural,
            "key_check": stress(new, b["identity"]), "accepted_pairs": active, **trace, "expected_selection": projection,
            "selection_check": None if export is None else verify_export(new, Path(export))}


def encode(report):
    return (json.dumps(report, ensure_ascii=False, sort_keys=True, allow_nan=False,
                       separators=(",", ":")) + "\n").encode("utf-8")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    parser.add_argument("report", type=Path)
    parser.add_argument("--export", type=Path, help="actual query export of after-plan keep rows")
    parser.add_argument("--preview", type=Path, help="optional script-free review page (.html)")
    parser.add_argument("--verify", action="store_true", help="recompute and compare a saved report")
    args = parser.parse_args(argv)
    try:
        result = compare(args.before, args.after, args.export)
        data = encode(result)
        outputs = [(args.report, data)]
        if args.preview:
            from scope_page import render
            require(args.preview.suffix.casefold() in {".htm", ".html"}, "use an HTML preview path")
            require(args.preview.resolve() != args.report.resolve(), "use distinct output paths")
            outputs.append((args.preview, render(result)))
        for dst, payload in outputs:
            require(not dst.is_symlink() and dst.parent.is_dir(), "linked output or missing directory")
            if args.verify:
                require(dst.is_file() and dst.stat().st_size == len(payload),
                        "report missing or different size")
                with dst.open("rb") as stream:
                    require(stream.read(len(payload) + 1) == payload, "report differs from recomputation")
            else:
                require(not dst.exists(), "output exists")
        if not args.verify:
            for dst, payload in outputs:
                with dst.open("xb") as stream:
                    stream.write(payload)
        selection = result["selection_check"]
        print(json.dumps({"affected": result["affected"], "identity_pairs": result["identity_pairs"],
                          "accepted_pairs": result["accepted_pairs"], "signals": result["signals"],
                          "export_ok": None if selection is None else selection["ok"]}, sort_keys=True))
        return 3 if selection and not selection["ok"] else 0
    except (OSError, ValueError, csv.Error, RecursionError) as exc:
        print("scope_check:", str(exc)[:450], file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
