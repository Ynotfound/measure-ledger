"""Reconcile two tabular sources without guessing an observation identity."""

from __future__ import annotations

from collections import Counter, defaultdict
from fractions import Fraction

from audit import records
from plan import _fields, _label, _markers, number
from tables import require

SIDES = ("left", "right")
LIMIT = 200_000  # Bound the number of projected observations times columns.


def validate_reconciliation(p):
    _fields(p, ["mode", "left", "right", "fields"], ["key", "missing", "title", "digits"])
    require(p["mode"] == "reconcile", "expected reconcile mode")
    if "title" in p:
        require(_label(p["title"]), "invalid title")
    digits = p.get("digits", 3)
    require(type(digits) is int and 0 <= digits <= 10, "invalid decimals")
    _markers(p.get("missing", []))
    for side in SIDES:
        part = p[side]
        _fields(part, ["path"], ["table"])
        require(all(map(_label, part.values())), "invalid source path or table")
    keys = p.get("key", {})
    require(
        type(keys) is dict and (keys or "key" not in p),
        "use a nonempty key map or omit it for a multiset comparison",
    )
    require(all(map(_label, [*keys, *keys.values()])), "invalid key column")
    fields = p["fields"]
    require(
        type(fields) is dict and bool(fields) and all(map(_label, fields)), "provide at least one field"
    )
    right = list(keys.values())
    for name, spec in fields.items():
        require(name not in keys, "a key cannot be a response column")
        if type(spec) is str:
            require(_label(spec), "invalid text column name")
            right.append(spec)
            continue
        _fields(spec, ["right", "unit"], ["left_scale", "right_scale", "atol"])
        require(_label(spec["right"]) and _label(spec["unit"]), "invalid metric name or unit")
        right.append(spec["right"])
        for side in SIDES:
            require(number(spec.get(side + "_scale", 1)) > 0, "scale must be positive")
        tol = number(spec.get("atol", 0))
        require(tol >= 0, "negative tolerance")
        require(keys or tol == 0, "nonzero tolerance requires observation keys")
    require(len(set(right)) == len(right), "right-hand columns must be distinct")


def _value(x):
    return None if x is None else str(x)


def _mean(seq):
    return sum(seq, Fraction()) / len(seq) if seq else None


def _contrast(values, paired):
    """Bridge two marginal means via the complete unique pairs, in exact arithmetic."""
    a, b = (_mean(values[k]) for k in SIDES)
    c, d = (_mean(paired[k]) for k in SIDES)
    observed = None if a is None or b is None else b - a
    parts = None
    if c is not None:
        require(len(paired["left"]) == len(paired["right"]), "pair counts disagree")
        pieces = [c - a, d - c, b - d]
        require(sum(pieces) == observed, "mean bridge failed")
        parts = dict(
            zip(["left_composition", "paired_revision", "right_composition"], map(_value, pieces))
        )
    return dict(
        left_mean=_value(a),
        right_mean=_value(b),
        gap=_value(observed),
        paired_left=_value(c),
        paired_right=_value(d),
        paired_n=len(paired["left"]),
        parts=parts,
    )


def _as_number(raw, factor, missing):
    if raw in missing:
        return "missing", None
    try:
        return "ok", number(raw) * factor
    except ValueError:
        return "invalid", None


def _prepare(p, tables):
    keys = p.get("key", {})
    fields = sorted(p["fields"])
    converted = {}
    metadata = {}
    missing = {None, ""} | _markers(p.get("missing", []))
    for side in SIDES:
        table = tables[side]
        left = side == "left"
        keycols = [k if left else keys[k] for k in sorted(keys)]
        mapping, factors = {}, {}
        for f in fields:
            spec = p["fields"][f]
            other = spec if isinstance(spec, str) else spec["right"]
            mapping[f] = f if left else other
            if isinstance(spec, dict):
                factors[f] = number(spec.get(side + "_scale", 1))
        columns = table["columns"]
        needed = set(keycols + list(mapping.values()))
        require(needed.issubset(columns), f"{side} lacks fields {sorted(needed - set(columns))}")
        require(len(table["rows"]) * len(needed) <= LIMIT, "reduce the projection size")
        metadata[side] = dict(
            n=len(table["rows"]),
            keys=keycols,
            columns=mapping,
            omitted=sorted(set(columns) - needed),
            content_sha256=table["content_sha256"],
        )
        ids = []
        data = {}
        for i, row in records(table):
            key = tuple(row[k] for k in keycols)
            if any(x in missing or not x.strip() for x in key):
                key = None
            values = {}
            for f, col in mapping.items():
                raw = row[col]
                if f in factors:
                    values[f] = _as_number(raw, factors[f], missing)
                elif raw in missing:
                    values[f] = "missing", None
                else:
                    values[f] = "ok", raw
            if not keycols:
                key = (
                    tuple(values[f][1] for f in fields)
                    if all(x[0] == "ok" for x in values.values())
                    else None
                )
            ids.append((i, key))
            data[i] = values
        converted[side] = ids, data
    return metadata, converted


def _group(data, keyed):
    """A record belongs to one group only. Ambiguous groups never form pairs."""
    by_key = defaultdict(lambda: [[], []])
    for pos, side in enumerate(SIDES):
        for i, key in data[side][0]:
            if key is None:
                state = "absent_key" if keyed else "incomplete"
                yield state, [i] if pos == 0 else [], [i] if pos == 1 else []
            else:
                by_key[key][pos].append(i)
    for left, right in by_key.values():
        if not keyed:
            yield "multiset", left, right
        elif len(left) > 1 or len(right) > 1:
            yield "ambiguous", left, right
        elif not left:
            yield "right_only", [], right
        elif not right:
            yield "left_only", left, []
        else:
            yield "pair", left, right


def reconcile(p, tables):
    validate_reconciliation(p)
    keyed = "key" in p
    metadata, data = _prepare(p, tables)
    measures = sorted(f for f, spec in p["fields"].items() if isinstance(spec, dict))
    tolerance = {f: number(p["fields"][f].get("atol", 0)) for f in measures}
    pairs = {f: {k: [] for k in SIDES} for f in measures}
    totals = {k: Counter() for k in SIDES}
    tally = {f: Counter() for f in p["fields"]}
    groups = []
    same = near = changed = issues = 0
    for state, a, b in _group(data, keyed):
        g = dict(id=len(groups) + 1, left=a, right=b, state=state)
        groups.append(g)
        if state == "multiset":
            count = min(len(a), len(b))
            g["common"] = count
            same += count
            totals["left"]["common"] += count
            totals["right"]["common"] += count
            if len(a) > count:
                totals["left"]["left_only"] += len(a) - count
            if len(b) > count:
                totals["right"]["right_only"] += len(b) - count
            changed += abs(len(a) - len(b))
            continue
        if state == "pair":
            diff = {}
            for f in sorted(tally):
                ls, lv = data["left"][1][a[0]][f]
                rs, rv = data["right"][1][b[0]][f]
                if ls != "ok" or rs != "ok":
                    diff[f] = dict(state="unresolved", left=ls, right=rs)
                    issues += 1
                else:
                    if f in measures:
                        pairs[f]["left"].append(lv)
                        pairs[f]["right"].append(rv)
                    if lv != rv:
                        if f in measures:
                            reason = "within_tolerance" if abs(rv - lv) <= tolerance[f] else "revised"
                            diff[f] = dict(state=reason, delta=str(rv - lv))
                        else:
                            diff[f] = dict(state="revised")
                tally[f][diff[f]["state"] if f in diff else "equal"] += 1
            flags = {d["state"] for d in diff.values()}
            if "revised" in flags:
                state = "revised"
                changed += 1
            elif "unresolved" in flags:
                state = "unresolved"
            elif "within_tolerance" in flags:
                state = "within_tolerance"
                near += 1
            else:
                state = "equal"
                same += 1
            g.update(state=state, differences=diff)
        elif state in ("left_only", "right_only"):
            changed += 1
        if a:
            totals["left"][state] += len(a)
        if b:
            totals["right"][state] += len(b)
    stats = {}
    for f, spec in p["fields"].items():
        counts = {k: Counter(row[f][0] for row in data[k][1].values()) for k in SIDES}
        stats[f] = dict(validity=counts, classified_pairs=tally[f])
        if f in measures:
            values = {k: [row[f][1] for row in data[k][1].values() if row[f][0] == "ok"] for k in SIDES}
            stats[f].update(
                unit=spec["unit"], atol=str(tolerance[f]), means=_contrast(values, pairs[f])
            )
    for k in SIDES:
        require(sum(totals[k].values()) == metadata[k]["n"], "record accounting failed")
    held = sum(
        counts[v] for counts in totals.values() for v in ("absent_key", "ambiguous", "incomplete")
    )
    if not all(metadata[k]["n"] for k in SIDES):
        outcome = "empty_source"
    elif held or issues:
        outcome = "needs_review"
    elif changed:
        outcome = "different"
    elif near:
        outcome = "within_tolerance"
    else:
        outcome = "equal"
    change_counts = {
        "left_only": totals["left"]["left_only"],
        "right_only": totals["right"]["right_only"],
    }
    if keyed:
        change_counts["revised"] = totals["left"]["revised"]
    require(sum(change_counts.values()) == changed, "change accounting failed")
    result = dict(
        change_counts=change_counts,
        status=outcome,
        comparison="keyed" if keyed else "multiset",
        sources=metadata,
        accounting=totals,
        fields=stats,
        groups=len(groups),
        exact=same,
        within_tolerance=near,
        changed=changed,
        unpaired_for_review=held,
        unresolved_pair_cells=issues,
    )
    return result, groups
