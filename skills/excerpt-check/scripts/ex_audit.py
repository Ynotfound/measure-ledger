"""Preserve extraction identities and isolate conflicts before reporting measurements."""
from __future__ import annotations

from collections import Counter, defaultdict

from ex_io import Files, JsonNumber, MAX_ROWS, require, rows
from ex_rules import Rules
from ex_source import Evidence
from ex_values import Invalid, token

MEANING = {
    "F01": "One label per required field",
    "F02": "Declared markers stay missing",
    "F03": "Each extraction ID must be unique",
    "A01": "Trim and NFC, then apply only declared aliases",
    "N01": "Use only the named decimal and grouping convention",
    "N02": "Keep the measurement type and check ordering",
    "U01": "Per-metric affine scale, no offset for a spread",
    "U02": "Check target-unit thresholds",
    "E01": "Read a fixed source line and delimit the original span",
    "E02": "Require the same paper, locator, metric and context",
    "E03": "Compare exact number, bounds and measurement type",
    "D01": "Group only within one observation identity",
    "D02": "Hold unresolved differences, never pick by rounding",
    "D03": "For equal valid readings use the smallest extraction ID",
    "P01": "Round to nearest, with ties to even, for display only",
}


def normalized(rules, mapped, system, flags):
    if system is None:
        return None, None
    metric_name = mapped.get("metric")
    if metric_name is None:
        return None, None
    if metric_name not in rules.metrics:
        flags.append("A01.unknown_metric")
        return None, None
    metric = rules.metrics[metric_name]
    if "unit" in mapped and mapped["unit"] not in metric.units:
        flags.append("U01.unknown_unit")
        return None, None
    if "unit" not in mapped or "value" not in mapped:
        return None, None
    try:
        y, steps = metric.convert(mapped["value"], mapped["unit"], system)
    except Invalid as exc:
        flags.append(str(exc))
        return None, None
    if not y.inside(metric.lo, metric.hi):
        flags.append("U02.outside_limits")
    return y, steps


def resolve(ids, ledger, values, group_id, key, fields):
    items = [ledger[i] for i in ids]
    states = {values[i] for i in ids if values[i] is not None}
    usable = [i for i in ids if not ledger[i]["issues"]]
    recognized = any(ledger[i]["source"]["status"] == "matched" for i in usable)
    conflict = len(states) > 1
    if not recognized and conflict:
        for entry in items:
            entry["issues"].append("D02.disagreement")
        usable = []
    elif not recognized and len(usable) < len(ids) and usable:
        # Without an independent reference a partially unreadable copy might disagree.
        for i in usable:
            ledger[i]["issues"].append("D02.incomplete_peer")
        usable = []
    selection = None
    if usable:
        require(len({values[i] for i in usable}) == 1, "inconsistent comparable evidence")
        keep = min(usable, key=lambda i: ledger[i]["mapped"]["id"])
        selection = ledger[keep]["mapped"]["id"]
        for i in usable:
            row = ledger[i]
            row["status"] = "keep" if i == keep else "copy"
            row["representative"] = selection
    for item in items:
        item["group"] = group_id
    return {"group": group_id, "identity": dict(zip(fields, key, strict=True)),
            "members": [m["ref"] for m in items], "different_values": conflict,
            "basis": "source" if recognized else ("unresolved" if not usable else "locator"),
            "representative": selection}


def audit(plan):
    fs = Files(plan)
    rules = Rules(fs.plan)
    refs = Evidence(fs, rules)
    ledger, values = [], []
    ids, groups = defaultdict(list), defaultdict(list)
    profiles = []
    for src in rules.sources:
        name = src["file"]
        raw = fs.read(name, src.get("encoding", "utf-8-sig"))
        unused, count = set(), 0
        for count, line, row in rows(name, raw):
            i = len(ledger)
            require(i < MAX_ROWS, "input row limit reached")
            mapped, labels, extra, flags = rules.map_row(row)
            system = src.get("numbers")
            if system is None:
                label = src["number_column"]
                if label in extra:
                    extra.remove(label)
                    labels["@numbers"] = [label]
                    system = src["formats"].get(token(row[label] or ""))
                if system is None:
                    flags.append("N01.unknown_number_format")
            # A native JSON number always has a decimal point, never grouping marks.
            literal = "value" in mapped and isinstance(row[labels["value"][0]], JsonNumber)
            if literal:
                system = "point"
            unused.update(extra)
            key = rules.key(mapped)
            if key is not None:
                groups[key].append(i)
            if "id" in mapped:
                ids[mapped["id"]].append(i)
            y, steps = normalized(rules, mapped, system, flags)
            values.append(y)
            source = refs.compare(key, y, flags)
            changed = [k for k, v in mapped.items() if v != row[labels[k][0]]]
            ledger.append({
                "ref": f"R{i + 1:05d}", "file": name, "record": count, "lines": line,
                "numbers": "json" if literal else system, "raw": row, "columns": labels, "unmapped": extra,
                "mapped": mapped, "changed_fields": changed, "conversion": steps,
                "source": source, "issues": flags, "status": "review", "group": None,
                "representative": None,
            })
        profiles.append({"file": name, "records": count, "unmapped": sorted(unused)})
    for idx in ids.values():
        if len(idx) > 1:
            for i in idx:
                ledger[i]["issues"].append("F03.duplicate_id")
    compared = [resolve(groups[k], ledger, values, f"G{n:05d}", k, rules.key_fields)
                for n, k in enumerate(sorted(groups), 1)]
    decisions = {g["group"]: g for g in compared}
    kept, review = [], []
    changes = []
    for item in ledger:
        mode = item["status"]
        flags = item["issues"]
        require((mode == "review") == bool(flags), "unexplained row decision")
        mapped = item["mapped"]
        applied = ["F01", "F02", "F03", "A01"]
        if item["conversion"]:
            applied.extend(["N01", "N02", "U01", "U02", "P01"])
        if item["source"]["status"] not in ("locator_only", "unlinked"):
            applied.append("E02")
        if "anchor" in item["source"]:
            applied.append("E01")
        if item["source"]["status"] in ("mismatch", "matched"):
            applied.append("E03")
        if item["group"]:
            applied.extend(["D01", "D02"])
        if mode != "review":
            applied.append("D03")
        item["rules"] = sorted(set(applied) | {s.split(".")[0] for s in flags})
        summary = {"ref": item["ref"], "id": mapped.get("id"), "group": item["group"],
                   "source": item["source"], "status": mode}
        if mode == "review":
            review.append(summary | {"issues": flags})
        elif mode == "keep":
            g = decisions[item["group"]]
            v = item["conversion"]
            kept.append(summary | {"identity": g["identity"], "unit": v["target"],
                                   "reading": v["result"]})
        changes.append(summary | {"columns": item["columns"], "fields": item["changed_fields"],
                                   "issues": flags, "rules": item["rules"],
                                   "representative": item["representative"]})
    sources = Counter(r["source"]["status"] for r in ledger)
    unlinked = sorted(set(refs.items) - refs.used)
    no_data = [p["file"] for p in profiles if not p["records"]]
    caution = bool(review or unlinked or no_data or sources["locator_only"])
    outcome = ("no_result" if not kept else "partial" if caution else "complete")
    report = {
        "case_id": rules.case, "status": outcome, "plan": fs.plan_name, "inputs": fs.manifest(),
        "rows": len(ledger), "groups": len(compared), "kept": len(kept),
        "copies": len(ledger) - len(kept) - len(review), "review": len(review),
        "sources": dict(sorted(sources.items())), "unused_anchors": unlinked,
        "empty_tables": no_data, "profiles": profiles,
        "source_backed": sum(r["source"]["status"] == "matched" for r in kept),
        "measurement_types": dict(sorted(Counter(k["reading"]["kind"] for k in kept).items())),
        "issues": dict(sorted(Counter(t for r in ledger for t in r["issues"]).items())),
        "different_readings": sum(g["different_values"] for g in compared),
        "identity": rules.key_fields, "rules": MEANING,
    }
    if refs.tables:
        report["source_tables"] = refs.tables
        report["rules"] = MEANING | {"E01": "Read a bounded source span or an independent table cell and its unit"}
    return {"report": report, "measurements": kept, "review": review,
            "groups": compared, "ledger": ledger, "anchors": refs.items, "changes": changes}
