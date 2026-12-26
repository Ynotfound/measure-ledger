"""Check selected numeric claims in a final result against a recomputed study.

Usage: python claims.py FOLDER RESULT_JSON LINKS_JSON [--case CASE_JSON]
A target is an array of exact object keys and zero-based array indices.
The links file is declarative. It never executes code or edits results.
"""
import argparse
from decimal import Decimal, localcontext
from fractions import Fraction
import json
from pathlib import Path
import sys

import study
from tables import _bad_number, _unique, read_json, require

TOTALS = {"total", "kept_any", "kept_all", "held_all", "raw_pairs", "excess_copies",
          "lookup_without_key", "unreferenced_lookup", "repeated_identity_groups"}
STATS = {"mean", "median", "sum", "min", "max", "q1", "q3", "n", "sample_sd",
         "expanded_mean", "mean_change", "expanded_n"}


def traverse(data, path):
    require(isinstance(path, list) and path, "target must be a nonempty path")
    for key in path:
        if type(key) is int:
            require(isinstance(data, list) and 0 <= key < len(data), "bad array index")
        else:
            require(isinstance(key, str) and isinstance(data, dict) and key in data, "absent key")
        data = data[key]
    return data


def expected(summary, link):
    require(isinstance(link, dict) and set(link) <= {"target", "stat", "metric", "group", "round"},
            "unknown link option")
    key = link["stat"]
    if "comparison" in summary:
        require("group" not in link, "a source comparison has no group selector")
        if key in summary["change_counts"]:
            require("metric" not in link, "change counts have no metric")
            return summary["change_counts"][key]
        if key in ("groups", "exact", "within_tolerance", "changed",
                   "unpaired_for_review", "unresolved_pair_cells"):
            require("metric" not in link, "comparison totals have no metric")
            return summary[key]
        means = summary["fields"][link["metric"]]["means"]
        if key in ("left_composition", "paired_revision", "right_composition"):
            return means["parts"][key] if means["parts"] else None
        require(key in ("left_mean", "right_mean", "paired_left", "paired_right", "gap", "paired_n"),
                "unknown source statistic")
        return means[key]
    if key in TOTALS:
        require("metric" not in link and "group" not in link, "row totals have no metric/group")
        return summary[key]
    m = summary["metrics"][link["metric"]]
    if key in ("held", "kept"):
        require("group" not in link, "metric totals have no group")
        return m[key]
    require(key in STATS, "unknown statistic")
    rows = [row for row in m["groups"] if row["group"] == link["group"]]
    require(len(rows)==1, "group not found")
    return rows[0]["exact"].get(key, rows[0][key])


def matches(observed, reference, places=None):
    if reference is None:
        return observed is None
    if type(observed) not in (int, Decimal):
        return False
    if places is None:
        # Compare with the stored JSON numeric representation (binary64 for means).
        target = (Decimal(reference) if type(reference) is int
                  else Decimal(str(float(Fraction(str(reference))))))
    else:
        require(type(places) is int and 0 <= places <= 12, "round must be 0 to 12")
        q = Fraction(str(reference))
        with localcontext() as ctx:
            ctx.prec = 280
            target = Decimal(round(q * 10**places)).scaleb(-places)
    return Decimal(observed) == target


def check(folder, result, links, case=None):
    study.verify(folder)
    s = read_json(Path(folder) / "summary.json")
    answer = json.loads(Path(result).read_text("utf-8-sig"), parse_float=Decimal,
                        parse_constant=_bad_number, object_pairs_hook=_unique)
    require(isinstance(answer, dict), "result must be an object")
    if case is not None:
        task = read_json(case)
        require(isinstance(task, dict) and "case_id" in task and "case_id" in answer
                and type(answer["case_id"]) is type(task["case_id"])
                and task["case_id"] == answer["case_id"], "case_id missing or different")
    rules = read_json(links)
    require(isinstance(rules, list) and 0 < len(rules) <= 5000, "supply 1 to 5000 links")
    seen = set()
    failures = []
    for i, link in enumerate(rules, 1):
        try:
            require(isinstance(link, dict), "link must be an object")
            path = link["target"]
            observed = traverse(answer, path)
            require(tuple(path) not in seen, "duplicate target")
            seen.add(tuple(path))
            exp = expected(s, link)
            if not matches(observed, exp, link.get("round")):
                failures.append({"link": i, "reason": "numeric or null mismatch"})
        except (ValueError, KeyError, IndexError, TypeError):
            failures.append({"link": i, "reason": "unresolved or invalid link"})
    return {"linked": len(rules), "passed": len(rules)-len(failures),
            "case_id_checked": case is not None, "failed": failures}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("folder", "result", "links"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--case", type=Path)
    ns = parser.parse_args()
    try:
        report = check(ns.folder, ns.result, ns.links, ns.case)
    except (ValueError, OSError, KeyError, TypeError, ArithmeticError, RecursionError) as exc:
        print(json.dumps({"error": type(exc).__name__, "detail": str(exc)}), file=sys.stderr)
        return 2
    print(json.dumps(report))
    return 1 if report["failed"] else 0


if __name__ == "__main__":
    sys.exit(main())
