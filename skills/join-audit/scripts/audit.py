"""Quantify join multiplicity without materializing a Cartesian product."""
from collections import Counter, defaultdict
from fractions import Fraction
from itertools import combinations
import math

from plan import Parser, check_columns, validate
from tables import require


def records(table):
    for i, row in enumerate(table["rows"], 1):
        yield i, dict(zip(table["columns"], row))


def _strata(p, inputs, parser):
    """Store each dimension record ID once. Large match sets never copy into fact rows."""
    index = defaultdict(list)
    unused_key = []
    group = p["group"]
    on = p["lookup"]["on"]
    right = [on[k] for k in sorted(on)]
    for n, row in records(inputs["lookup"]):
        key = parser.key(row, right)
        if key is None:
            unused_key.append(n)
        else:
            index[key].append((n, parser.text(row[group])))
    matches = {}
    for i, (key, members) in enumerate(sorted(index.items()), 1):
        labels = {label for _, label in members}
        state = "unique"
        if None in labels:
            state = "missing_label"
        elif len(labels) > 1:
            state = "conflicting_labels"
        elif len(members) > 1:
            state = "folded" if p["lookup"].get("equal") == "fold" else "repeated_label"
        matches[key] = dict(id=i, lookup_records=[n for n, _ in members], state=state,
                            group=next(iter(labels)) if len(labels) == 1 else None, references=0)
    return matches, unused_key


def _quantile(values, quarter):
    i, rem = divmod((len(values) - 1) * quarter, 4)
    return values[i] if not rem else values[i] + (values[i+1] - values[i]) * Fraction(rem, 4)


def _describe(points):
    """Each point carries the exact standardized value and the number of raw matches."""
    values = sorted(x for x, _ in points)
    n = len(values)
    if not n:
        empty = ["sum", "mean", "min", "q1", "median", "q3", "max", "sample_sd",
                 "expanded_mean", "mean_change"]
        return {"n": 0, "expanded_n": 0, **dict.fromkeys(empty), "exact": {}}
    total = sum(values, Fraction())
    average = total / n
    weight = sum(w for _, w in points)
    repeated = sum((v*w for v, w in points), Fraction()) / weight
    v = dict(sum=total, mean=average, min=values[0], max=values[-1],
             q1=_quantile(values, 1), median=_quantile(values, 2), q3=_quantile(values, 3),
             expanded_mean=repeated, mean_change=repeated - average)
    sd = None
    if n > 1:
        variance = sum((x-average)**2 for x in values) / (n-1)
        sd = math.sqrt(float(variance))
    return dict(n=n, sample_sd=sd, expanded_n=weight,
                **{k: float(x) for k, x in v.items()}, exact={k: str(x) for k, x in v.items()})


def _order_diff(bins):
    changed = []
    for a, b in combinations((g for g in bins if g["n"]), 2):
        def gap(k):
            return Fraction(a["exact"][k]) - Fraction(b["exact"][k])
        one, many = gap("mean"), gap("expanded_mean")
        if one * many < 0 or bool(one) != bool(many):
            changed.append({"a": a["group"], "b": b["group"],
                            "kind": "reversal" if one * many < 0 else "tie_change",
                            "gap": float(one), "expanded_gap": float(many)})
    return changed


def analyze(plan, inputs):
    validate(plan)
    check_columns(plan, inputs)
    data = inputs["data"]
    parser = Parser(plan)
    grain = plan["data"].get("grain", [])
    counts = Counter(parser.key(row, grain) for _, row in records(data)) if grain else {}
    join = "lookup" in plan
    left = sorted(plan["lookup"]["on"]) if join else []
    matches, keyless = _strata(plan, inputs, parser) if join else ({}, [])
    groups, log = set(), []
    totals = Counter()
    mapping = Counter()
    series = {m: defaultdict(list) for m in sorted(plan["metrics"])}
    routes = {m: Counter() for m in series}
    for i, row in records(data):
        why = None
        if grain:
            identity = parser.key(row, grain)
            if identity is None:
                why = "missing_identity"
            elif counts[identity] != 1:
                why = "repeated_identity"
        reference, group, copies = None, None, 0
        if join:
            key = parser.key(row, left)
            found = matches.get(key)
            if found is None:
                state = "missing_key" if key is None else "unmatched"
            else:
                found["references"] += 1
                state, group = found["state"], found["group"]
                copies = len(found["lookup_records"])
                reference = found["id"]
        else:
            group = parser.text(row[plan["group"]]) if "group" in plan else "All"
            state = "direct" if group is not None else "missing_label"
            copies = 1
        mapping[state] += 1
        if state not in ("unique", "folded", "direct"):
            why = why or state
        if group is not None:
            require(len(group) <= 180 and group.isprintable() and group.strip(),
                    "unprintable, overlong or blank group label")
            groups.add(group)
            require(len(groups) <= 60, "over 60 groups, choose a reporting stratum")
        totals["all"] += 1
        totals["raw_pairs"] += copies
        totals["excess_copies"] += max(0, copies - 1)
        ledger = dict(record=i, bucket=reference, mapping=state, multiplicity=copies,
                      group=group, structural_hold=why, cells={})
        accepted = 0
        for name in series:
            code, x = parser.measure(row, name)
            route = why or code
            if route == "ok":
                series[name][group].append((x, copies))
                accepted += 1
            routes[name][route] += 1
            ledger["cells"][name] = dict(parse=code, route=route,
                                          standardized=None if x is None else str(x))
        totals["any"] += accepted > 0
        totals["complete"] += accepted == len(series)
        log.append(ledger)
    n = len(log)
    metrics = {}
    for name, values in series.items():
        bins = [dict(group=g, **_describe(values[g])) for g in sorted(groups)]
        valid = routes[name]["ok"]
        require(sum(c["n"] for c in bins) == valid and sum(routes[name].values()) == n,
                "internal row accounting error")
        metrics[name] = dict(unit=plan["metrics"][name]["unit"],
                             kept=valid, held=n - valid, routes=dict(routes[name]),
                             groups=bins, changes=_order_diff(bins))
    unused = sum(len(v["lookup_records"]) for v in matches.values() if not v["references"])
    summary = dict(title=plan.get("title", "Group means"), version=1,
                   group_column=plan.get("group"), total=n,
                   join=join, raw_pairs=totals["raw_pairs"] if join else None,
                   excess_copies=totals["excess_copies"], mapping=dict(mapping),
                   lookup_without_key=len(keyless), unreferenced_lookup=unused,
                   repeated_identity_groups=sum(k is not None and v > 1 for k, v in counts.items()),
                   kept_any=totals["any"], kept_all=totals["complete"],
                   held_all=n-totals["any"], metrics=metrics,
                   status="empty" if not totals["any"] else "review" if (
                       totals["complete"] < n or mapping["folded"] or unused or keyless
                   ) else "complete")
    return summary, log, {"buckets": list(matches.values()), "without_key": keyless}
