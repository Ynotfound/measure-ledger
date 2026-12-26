"""Design checks and grouping. No inference is based on a guessed identifier or unit."""

from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation
import math
import re
import statistics

from ua_io import canonical, need, namesafe


def number(x):
    return type(x) in (int, float) and math.isfinite(x)


def word(x):
    return isinstance(x, str) and x == x.strip() and len(x) > 0


def fields(seq, names):
    return (
        isinstance(seq, list)
        and all(word(x) and x in names for x in seq)
        and len(set(seq)) == len(seq)
    )


def validate(plan, src):
    namesafe(
        plan,
        "case_id source basis unit_key record_key design duplicates replicates group groups "
        "outcomes missing max_loss confidence seed correlations filters export_locator",
        "plan",
    )
    s = plan.get("source")
    namesafe(s, "path table sheet expected_rows sha256", "source")
    need(word(s.get("path")), "Declare a source path")
    if "expected_rows" in s:
        need(
            type(s["expected_rows"]) is int and s["expected_rows"] == len(src["rows"]),
            "Row count mismatch",
        )
    if "sha256" in s:
        need(s["sha256"] == src["sha256"], "Source digest mismatch")
    names = src["fields"]
    need(
        word(plan.get("case_id")) and word(plan.get("basis")),
        "Give a case_id and explain the independent unit",
    )
    design = plan.get("design")
    need(design in ("paired", "independent"), "Choose paired or independent from the design")
    units = plan.get("unit_key")
    need(
        units == "row" or fields(units, names) and units,
        "Supply unit_key columns or explicitly choose row",
    )
    records = plan.get("record_key", [])
    need(fields(records, names), "Unknown or repeated record_key fields")
    dup = plan.get("duplicates", "keep")
    need(
        dup in ("keep", "collapse_exact") and (dup == "keep" or records),
        "Collapsing copies requires a record_key",
    )
    agg = plan.get("replicates", "stop")
    need(agg in ("stop", "mean", "median"), "Choose a replicate policy")
    need(agg == "stop" or units != "row", "A row is already a single observation")
    g, order = plan.get("group"), plan.get("groups", [])
    need(
        isinstance(order, list) and all(map(word, order)) and len(set(order)) == len(order),
        "groups must be ordered distinct labels stored as strings",
    )
    need(
        (g in names and order and len(order) <= 20) or (g is None and not order),
        "Declare the group column and all its labels in comparison order, or omit both",
    )
    if design == "paired":
        need(
            len(order) == 2 and units != "row" and g not in units,
            "Use two labels and an explicit key shared by both conditions",
        )
    if units != "row":
        need(
            g not in units,
            "Check independence across arms before defining IDs. Exclude group from unit_key.",
        )
    filters = plan.get("filters", {})
    need(
        isinstance(filters, dict)
        and all(
            k in names and isinstance(v, list) and v and all(map(word, v)) for k, v in filters.items()
        ),
        "Filters are allowed string labels keyed by column",
    )
    missing = plan.get("missing", [""])
    need(
        isinstance(missing, list) and all(isinstance(x, str) for x in missing),
        "missing must be literal strings",
    )
    need(not set(order).intersection(missing), "A group label cannot be a missing token")
    for k, v, maximum in [("max_loss", 0.2, 1), ("confidence", 0.95, 1)]:
        p = plan.get(k, v)
        need(number(p) and 0 <= p < maximum, f"Invalid {k}")
    need(0.5 <= plan.get("confidence", 0.95) <= 0.9999, "Unsupported confidence level")
    need(
        type(plan.get("seed", 2601)) is int and 0 <= plan.get("seed", 2601) < 2**32,
        "seed must be a 32-bit nonnegative integer",
    )
    outcomes = plan.get("outcomes")
    need(isinstance(outcomes, list) and 1 <= len(outcomes) <= 40, "Declare 1 to 40 numeric outcomes")
    selected = []
    for o in outcomes:
        namesafe(o, "field label unit unit_field convert bounds method important", "outcome")
        k = o.get("field")
        need(
            k in names and k not in selected and k != g and word(o.get("label", k)),
            "Unknown or repeated outcome",
        )
        need(
            k not in records and (units == "row" or k not in units),
            "An outcome cannot be its own identifier",
        )
        selected.append(k)
        u = o.get("unit")
        need(
            word(u) and u.lower() not in {"?", "unknown", "n/a", "未知", "待定"},
            f"Confirm the unit of {k} from the dictionary",
        )
        uf = o.get("unit_field")
        need(uf is None or (uf in names and uf != k), "Unknown unit field")
        conversion = o.get("convert", {})
        need(
            isinstance(conversion, dict) and (uf or not conversion),
            "Declare a unit field to convert units",
        )
        need(
            all(word(name) and name != u and number(v) and v > 0 for name, v in conversion.items()),
            "Conversion factors must be positive factors into the stated output unit",
        )
        limits = o.get("bounds", [None, None])
        need(
            isinstance(limits, list)
            and len(limits) == 2
            and all(v is None or number(v) for v in limits)
            and (None in limits or limits[0] < limits[1]),
            "Invalid inclusive bounds",
        )
        need(
            o.get("method") in ("mean", "rank", "describe"),
            "Choose mean, rank or describe before examining p values",
        )
        need(
            number(o.get("important", 0))
            and o.get("important", 0) >= 0
            and ("important" not in o or o["method"] == "mean"),
            "Practical margins apply to mean differences in observed units",
        )
    if "export_locator" in plan:
        loc = plan["export_locator"]
        namesafe(loc, "field basis", "export_locator")
        col = loc.get("field")
        reserved = set(records + selected + ([] if units == "row" else units)) | set(filters) | {g}
        reserved.update(o.get("unit_field") for o in outcomes)
        need(
            dup == "collapse_exact"
            and col in names
            and col not in reserved
            and word(loc.get("basis")),
            "A documented unique export locator must be separate from identifiers and analysis fields",
        )
        marks = [label(r["cells"][col]) for r in src["rows"]]
        need(
            len(set(marks)) == len(marks) and not set(marks).intersection(set(missing) | {""}),
            "Export locator must be present and unique throughout the source",
        )
    pairs = plan.get("correlations", [])
    need(isinstance(pairs, list) and len(pairs) <= 20, "At most 20 predeclared correlations")
    for item in pairs:
        namesafe(item, "x y method group", "correlation")
        need(
            item.get("x") in selected and item.get("y") in selected and item["x"] != item["y"],
            "Correlation endpoints must be distinct outcomes",
        )
        need(item.get("method") in ("pearson", "spearman"), "Choose pearson or spearman")
        need(
            (item.get("group") in order if order else "group" not in item),
            "Declare a single arm for correlation when group is set",
        )
    need(len(set(map(canonical, pairs))) == len(pairs), "Repeated correlation declaration")


def label(x):
    return "" if x is None else str(x).strip()


def population(src, plan):
    missing = set(plan.get("missing", [])) | {""}
    record_key = plan.get("record_key", [])
    unit_key = plan["unit_key"]
    ordered = plan.get("groups") or ["all"]
    entries, records, exact, alerts = [], defaultdict(list), Counter(), []
    for row in src["rows"]:
        c = row["cells"]
        g = label(c[plan["group"]]) if plan.get("group") else "all"
        unit = [row["at"]] if unit_key == "row" else [label(c[k]) for k in unit_key]
        record = [label(c[k]) for k in record_key]
        e = dict(
            at=row["at"], cells=c, group=g, unit=unit, record=record, decision="eligible", copy_of=None
        )
        entries.append(e)
        if any(label(c[k]) not in labels for k, labels in plan.get("filters", {}).items()):
            e["decision"] = "outside_filter"
            continue
        exact[canonical(c)] += 1
        if record_key and not any(x in missing for x in record):
            records[tuple(record)].append(e)
        if record_key and any(x in missing for x in record):
            e["decision"] = "missing_record_key"
        elif unit_key != "row" and any(x in missing for x in unit):
            e["decision"] = "missing_unit_key"
        elif plan.get("group") and g in missing:
            e["decision"] = "missing_group"
        elif g not in ordered:
            e["decision"] = "undeclared_group"
    copies = sum(n - 1 for n in exact.values())
    if copies and not record_key:
        alerts.append("identical_values_kept_without_record_key")
    locator = plan.get("export_locator", {}).get("field")

    def measurement(e):
        return canonical({k: v for k, v in e["cells"].items() if k != locator})

    if locator:
        alerts.append("export_locator_not_compared:" + locator)
    for members in records.values():
        if len(members) < 2:
            continue
        if len({measurement(x) for x in members}) != 1:
            for x in members:
                x["decision"] = "conflicting_record_key"
        elif plan.get("duplicates") == "collapse_exact":
            for x in members[1:]:
                x["decision"] = "confirmed_copy"
                x["copy_of"] = members[0]["at"]
        else:
            for x in members:
                x["decision"] = "duplicate_key_unresolved"
    counts = Counter(e["decision"] for e in entries)
    blocks = [
        k
        for k in ("undeclared_group", "conflicting_record_key", "duplicate_key_unresolved")
        if counts[k]
    ]
    if plan["design"] == "independent":
        observed = defaultdict(set)
        for e in entries:
            if e["decision"] == "eligible":
                observed[tuple(e["unit"])].add(e["group"])
        if any(len(v) > 1 for v in observed.values()):
            blocks.append("unit_in_multiple_independent_groups")
    if not counts["eligible"]:
        blocks.append("no_eligible_records")
    return entries, dict(
        counts=dict(counts),
        identical_surplus=copies,
        export_locator=plan.get("export_locator"),
        warnings=alerts,
        blocks=blocks,
    )


NUMERIC = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")


def measure(e, spec, missing):
    c = e["cells"]
    raw = c[spec["field"]]
    unit = c[spec["unit_field"]] if spec.get("unit_field") else spec["unit"]
    item = dict(
        at=e["at"],
        group=e["group"],
        unit_id=e["unit"],
        raw=raw,
        source_unit=unit,
        reason=e["decision"],
        copy_of=e["copy_of"],
        value=None,
        factor=None,
    )
    if item["reason"] != "eligible":
        return item
    text = label(raw).replace("−", "-")
    if label(raw) in missing or text in missing:
        item["reason"] = "missing_value"
        return item
    if not NUMERIC.fullmatch(text) or len(text) > 70:
        item["reason"] = "not_numeric"
        return item
    factor = 1 if label(unit) == spec["unit"] else spec.get("convert", {}).get(label(unit))
    if factor is None:
        item["reason"] = "unknown_unit"
        return item
    item["factor"] = factor
    try:
        value = Decimal(text) * Decimal(str(factor))
        v = float(value)
        if not math.isfinite(v) or abs(v) > 1e100 or (value != 0 and abs(v) < 1e-100):
            raise ValueError
    except (ValueError, ArithmeticError, InvalidOperation):
        item["reason"] = "unsupported_magnitude"
        return item
    item["value"] = v
    lo, hi = spec.get("bounds", [None, None])
    if (lo is not None and v < lo) or (hi is not None and v > hi):
        item["reason"] = "outside_bounds"
    else:
        item["reason"] = "used"
    return item


def endpoint(plan, spec, entries, flow):
    missing = set(plan.get("missing", [])) | {""}
    rows = [measure(e, spec, missing) for e in entries]
    groups = plan.get("groups") or ["all"]
    blocks = flow["blocks"][:]
    warnings = flow["warnings"][:]
    rep = plan.get("replicates", "stop")
    paired = plan["design"] == "paired"
    expected = {g: set() for g in groups}
    buckets = defaultdict(list)
    for x in rows:
        if x["group"] in groups and x["reason"] not in {
            "outside_filter",
            "missing_unit_key",
            "missing_record_key",
            "missing_group",
            "confirmed_copy",
            "duplicate_key_unresolved",
            "conflicting_record_key",
            "undeclared_group",
        }:
            expected[x["group"]].add(tuple(x["unit_id"]))
        if x["reason"] == "used":
            buckets[x["group"], tuple(x["unit_id"])].append(x)
    repeated = [items for items in buckets.values() if len(items) > 1]
    if repeated and rep == "stop":
        blocks.append("replicate_policy_required")
        for items in repeated:
            for item in items:
                item["reason"] = "unresolved_replicates"
    if repeated and rep != "stop" and not plan.get("record_key"):
        warnings.append("replicate_identity_unchecked")
    summaries = {g: [] for g in groups}
    for (g, u), items in sorted(buckets.items()):
        if items[0]["reason"] != "used":
            continue
        xs = [x["value"] for x in items]
        estimate = statistics.median(xs) if rep == "median" else statistics.fmean(xs)
        summaries[g].append(
            dict(
                id=list(u),
                value=estimate,
                n_readings=len(xs),
                sources=[x["at"] for x in items],
                included=True,
                outlier=False,
            )
        )
    available = {g: {tuple(u["id"]) for u in units} for g, units in summaries.items()}
    if paired:
        complete = set.intersection(*available.values())
        denominator = set.union(*expected.values())
        for units in summaries.values():
            for u in units:
                u["included"] = tuple(u["id"]) in complete
        for x in rows:
            if x["reason"] == "used" and tuple(x["unit_id"]) not in complete:
                x["reason"] = "unmatched_pair"
        if len(complete) != len(denominator):
            warnings.append("incomplete_pairs_excluded")
    counts = Counter(x["reason"] for x in rows)
    n_scope = len(rows) - counts["confirmed_copy"] - counts["outside_filter"]
    row_loss = 1 - counts["used"] / n_scope if n_scope else 1.0
    losses = {}
    for g in groups:
        members = [u for u in summaries[g] if u["included"]]
        denominator_g = len(denominator if paired else expected[g])
        unit_loss = 1 - len(members) / denominator_g if denominator_g else 1.0
        lines = [
            x
            for x in rows
            if x["group"] == g and x["reason"] not in {"outside_filter", "confirmed_copy"}
        ]
        kept = sum(x["reason"] == "used" for x in lines)
        lost = 1 - kept / len(lines) if lines else 1.0
        losses[g] = dict(
            rows=len(lines),
            used_rows=kept,
            row_loss=lost,
            expected_units=denominator_g,
            available_units=len(available[g]),
            included_units=len(members),
            unit_loss=unit_loss,
        )
        if max(lost, unit_loss) > plan.get("max_loss", 0.2) + 1e-12:
            blocks.append("excess_loss:" + g)
        if not members:
            blocks.append("empty_group:" + g)
    if row_loss > plan.get("max_loss", 0.2) + 1e-12:
        blocks.append("excess_loss_overall")
    for key in ("unknown_unit", "not_numeric", "unsupported_magnitude"):
        if counts[key]:
            blocks.append(key)
    if (
        counts["missing_value"]
        or counts["missing_group"]
        or counts["missing_record_key"]
        or counts["missing_unit_key"]
    ):
        warnings.append("missingness_needs_review")
    if counts["outside_bounds"]:
        warnings.append("out_of_range_excluded")
    check = Counter(
        loc
        for values in summaries.values()
        for unit in values
        if unit["included"]
        for loc in unit["sources"]
    )
    need(
        check == Counter(x["at"] for x in rows if x["reason"] == "used"),
        "A source is lost or duplicated",
    )
    return dict(
        field=spec["field"],
        label=spec.get("label", spec["field"]),
        unit=spec["unit"],
        method=spec["method"],
        groups=groups,
        decisions=rows,
        units=summaries,
        blocks=blocks,
        warnings=warnings,
        counts=dict(counts),
        row_loss=row_loss,
        loss_by_group=losses,
    )
