"""Stress a proposed observation key using retained records and accepted links."""
from __future__ import annotations

from collections import Counter, defaultdict


def locator(row):
    return {"file": row["file"], "record": row["record"], "id": row["mapped"]["id"]}


def omit(rows, keys, dropped):
    """All kept rows have distinct full keys. Delete only one context field."""
    reduced = [k for k in keys if k != dropped]
    totals, exact, display = Counter(), Counter(), Counter()
    first = {}
    examples = {}
    for r in rows:
        key = tuple(r["mapped"][k] for k in reduced)
        v = r["conversion"]
        reading = v["result"]
        scope = (key, v["target"], reading["kind"])
        value = (scope, tuple(sorted(reading["exact"].items())))
        shown = (scope, tuple(sorted(reading["display"].items())))
        for tag, marker in (("collision", key), ("equal", value), ("hidden", shown)):
            prev = first.setdefault((tag, marker), (r, value))
            if tag in examples or r is prev[0] or (tag == "hidden" and value == prev[1]):
                continue
            examples[tag] = [locator(prev[0]), locator(r)]
        totals[key] += 1
        exact[value] += 1
        display[shown] += 1

    def pairs(counts):
        return sum(n * (n - 1) // 2 for n in counts.values())

    all_pairs = pairs(totals)
    same = pairs(exact)
    looks_same = pairs(display)
    return {"field": dropped, "groups_at_risk": sum(n > 1 for n in totals.values()),
            "rows_at_risk": sum(n for n in totals.values() if n > 1),
            "pairs": all_pairs, "equal": same, "hidden": looks_same - same,
            "visible": all_pairs - looks_same, "examples": examples}


def unused(accepted):
    """Look for differing unused values under an identical literal column label."""
    rows = defaultdict(list)
    for row in accepted:
        rows[row["group"]].append(row)
    notes = []
    for records in rows.values():
        if len(records) == 1:
            continue
        first = {}
        found = {}
        for r in records:
            for label in r["unmapped"]:
                raw = r["raw"][label]
                # Keep null distinct from text and quoted digits distinct from numbers.
                literal = (type(raw), raw)
                other, ref = first.setdefault(label, (literal, r))
                if other != literal and label not in found:
                    found[label] = [locator(ref), locator(r)]
        if found:
            notes.append({"representative": records[0]["representative"],
                          "columns": {k: found[k] for k in sorted(found)}})
    return notes


def stress(index, keys):
    ordered = [index[k] for k in sorted(index)]
    accepted = [r for r in ordered if r["status"] != "review"]
    kept = [r for r in accepted if r["status"] == "keep"]
    dims = [k for k in keys if k not in ("paper", "place", "metric")]
    skipped = len(dims) > 32
    tests = [] if skipped else [omit(kept, keys, dim) for dim in dims]
    return {"kept": len(kept), "omission_skipped": skipped, "omit_one": tests,
            "varying_unmapped": unused(accepted)}
