"""Keep published estimates and their companions together, even across revisions."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
from fractions import Fraction
from pathlib import Path
import re
import sys
import tempfile

import ledger
from ledger import encoded, parse
import measure as m
from measure import InputError as InputError
from measure import only, render, require, text
import wide

VERSION = "1.3.0"
ROLES = {
    "interval": ("center", "low", "high"),
    "spread": ("center", "spread"),
    "share": ("count", "percent", "denominator"),
    "single": ("value",),
}
SPACE = " \t\r\n\u00a0\u202f\u3000\ufeff"
PAIRS = ("()", "[]", "（）", "［］", "【】")


def validate(plan):
    """Require an explicit layout per metric. Reject ambiguous separator grammars."""
    only(plan, "table layouts", "plan")
    rules, layouts = plan.get("table"), plan.get("layouts")
    names = m.validate(rules)
    require(
        isinstance(layouts, dict) and layouts.keys() == rules["metrics"].keys(),
        "declare exactly one layout per metric",
    )
    extra = set()
    for name, layout in layouts.items():
        spec = rules["metrics"][name]
        require(isinstance(layout, dict), "layout must be an object")
        kind = layout.get("kind")
        require(isinstance(kind, str) and kind in ROLES, "unknown layout")
        options = {
            "single": "",
            "spread": "separator",
            "interval": "brackets separator contains",
            "share": "brackets denominator places rounding percent_missing denominator_missing",
        }
        only(layout, "kind basis " + options[kind], "layout/" + name)
        require(
            wide.label(layout.get("basis")), "give a source for the layout and rules"
        )
        require(not spec.get("inline"), "provide the unit in a separate column")
        for conversion in spec.get("units", {}).values():
            scale, offset = m.transform(conversion)
            if kind == "share":
                require(scale == 1 and offset == 0, "counts cannot be rescaled")
            elif kind == "interval":
                require(scale > 0, "bounds require increasing conversions")
        if kind == "spread":
            require(layout.get("separator") in ("±", "+/-"), "declare ± or +/-")
        if kind in ("interval", "share"):
            require(
                layout.get("brackets") in PAIRS, "declare a matching pair of brackets"
            )
        if kind == "interval":
            sep = layout.get("separator")
            require(
                sep in (",", "，", ";", "；", "–", "至", " to "),
                "unsafe interval delimiter",
            )
            require(
                sep.translate(m.DIGITS)
                not in (spec.get("decimal", "."), spec.get("group")),
                "interval separator collides with numeric separators",
            )
            require(
                isinstance(layout.get("contains"), bool),
                "declare center containment policy",
            )
        if kind == "share":
            col = layout.get("denominator")
            require(
                wide.label(col) and col == text(col) and col not in names,
                "give a distinct denominator column",
            )
            extra.add(col)
            require(spec.get("integer"), "share requires an integer count")
            require(
                type(layout.get("places")) is int and 0 <= layout["places"] <= 80,
                "give the reported percent precision",
            )
            require(
                layout.get("rounding") in ("half_up", "half_even"),
                "declare percent rounding",
            )
            for field in ("percent_missing", "denominator_missing"):
                m.load_maps(layout.get(field, {}), field)
    return names + sorted(extra)


def trim(s, a, b):
    while a < b and s[a] in SPACE:
        a += 1
    while b > a and s[b - 1] in SPACE:
        b -= 1
    return a, b


def spans(s, layout):
    """Locate literal components. No best-effort number extraction or bracket repair."""
    a, b = trim(s, 0, len(s))
    kind = layout["kind"]
    if kind == "single":
        return [(a, b)]
    if kind == "spread":
        sep = layout["separator"]
        if s.count(sep) != 1:
            return None
        index = s.index(sep)
        return [trim(s, a, index), trim(s, index + len(sep), b)]
    left, right = layout["brackets"]
    if s.count(left) != 1 or s.count(right) != 1 or s[b - 1 : b] != right:
        return None
    index = s.index(left)
    first = trim(s, a, index)
    lo, hi = trim(s, index + 1, b - 1)
    if kind == "share":
        # A missing percent may be written without the sign only if explicitly missing.
        if lo < hi and s[hi - 1] in "%％":
            hi = trim(s, lo, hi - 1)[1]
        elif lo < hi and s[lo:hi] not in layout.get("percent_missing", {}):
            return None
        return [first, (lo, hi)]
    sep = layout["separator"]
    if s.count(sep, lo, hi) != 1:
        return None
    split = s.index(sep, lo, hi)
    return [first, trim(s, lo, split), trim(s, split + len(sep), hi)]


def role_spec(role, spec, layout):
    if role == "percent":
        return dict(
            target="%",
            decimal=spec.get("decimal", "."),
            lower=0,
            upper=100,
            missing=layout.get("percent_missing", {}),
            places=layout["places"],
        )
    if role == "denominator":
        return dict(
            target=spec["target"],
            integer=True,
            lower=1,
            missing=layout.get("denominator_missing", {}),
        )
    if role != "spread":
        return spec
    # Dispersion is a distance. Temperature offsets and mean limits do not apply.
    # Preserve exponent notation so a small valid factor does not hit the rule
    # parser's digit limit when expanded into a long rational denominator.
    units = {}
    for key, conv in spec.get("units", {}).items():
        factor = text(conv[0] if isinstance(conv, list) else conv)
        units[key] = "/".join(text(term).lstrip("+-") for term in factor.split("/"))
    result = {
        k: v for k, v in spec.items() if k not in ("upper", "integer", "range_action")
    }
    return dict(result, lower=0, units=units)


def component(role, token, mark, spec, layout, missing):
    """Reuse scalar parsing, without copying row flags or count sentinels to the percent."""
    if role in ("percent", "denominator"):
        mark, missing = spec["target"], {}
    local = {
        "keys": [],
        "metric": "m",
        "value": "v",
        "unit": "u",
        "metrics": {"part": spec},
        "missing": missing,
    }
    leaf = m.evaluate({"m": "part", "v": token, "u": mark}, 1, local, None)
    result = {k: leaf[k] for k in ("exact", "value", "unit", "conversion") if k in leaf}
    # Unit problems belong to the parent cell once, even if it has three parts.
    issues = [dict(i, field=role) for i in leaf["issues"] if i["field"] == "v"]
    changes = [dict(i, field=role) for i in leaf["changes"] if i["field"] == "v"]
    if role == "percent" and result["exact"] is not None:
        n = layout["places"]
        tail = re.escape(spec["decimal"]) + f"[0-9]{{{n}}}" if n else ""
        if not re.fullmatch(r"[+]?[0-9]+" + tail, token.translate(m.DIGITS)):
            issues.append(dict(field=role, code="percent_format", severity="review"))
    if role == "denominator" and result["exact"] is not None:
        if not re.fullmatch(r"[0-9]+", token.translate(m.DIGITS)):
            issues.append(
                dict(field=role, code="denominator_format", severity="review")
            )
    return result, issues, changes


def joint_checks(parts, layout):
    x = {k: Fraction(v["exact"]) for k, v in parts.items() if v["exact"] is not None}
    notes = []

    def note(field, code):
        notes.append(dict(field=field, code=code, severity="review"))

    if layout["kind"] == "interval":
        if "low" in x and "high" in x and x["low"] > x["high"]:
            note("low", "reversed_bounds")
        if layout["contains"] and "center" in x:
            if ("low" in x and x["low"] > x["center"]) or (
                "high" in x and x["center"] > x["high"]
            ):
                note("center", "outside_interval")
    if layout["kind"] == "share" and "count" in x:
        count, den = x["count"], x.get("denominator")
        if count < 0 or (den is not None and count > den):
            note("count", "impossible_count")
        elif (
            den
            and den > 0
            and count.denominator == den.denominator == 1
            and "percent" in x
        ):
            expected = render(100 * count / den, layout["places"], layout["rounding"])
            if Fraction(expected) != x["percent"]:
                note("percent", "share_disagreement")
    return notes


def inspect_row(raw, i, loc, plan):
    rules = plan["table"]
    vf, uf = rules["value"], rules["unit"]
    # Collect key, provenance, metric, unit and QC once. An empty placeholder prevents
    # the scalar path from interpreting a compound token. Its empty-value note is discarded.
    info = m.evaluate({**raw, vf: ""}, i, rules, loc)
    info["raw"] = raw
    info["parts"] = {}
    info["issues"] = [issue for issue in info["issues"] if issue["field"] != vf]
    del info["value"], info["exact"]
    name = info["metric"]
    if name not in plan["layouts"]:
        return info
    layout, spec = plan["layouts"][name], rules["metrics"][name]
    kind = info["kind"] = layout["kind"]
    info["layout_basis"] = layout["basis"]
    cell = raw[vf] if raw[vf] is not None else ""
    value = text(cell)
    missing = {**rules.get("missing", {}), **spec.get("missing", {})}
    if not value or value in missing:
        info["issues"].append(
            dict(
                field=vf,
                code="missing_value",
                severity="missing",
                reason=missing.get(value, "blank"),
            )
        )
    elif (parts := spans(cell, layout)) is None:
        info["issues"].append(dict(field=vf, code="layout_mismatch", severity="review"))
    else:
        fields = [vf] * len(parts)
        if kind == "share":
            fields.append(layout["denominator"])
            s = raw[fields[-1]] or ""
            parts.append(trim(s, 0, len(s)))
        roles = ROLES[kind]
        require(len(roles) == len(parts), "unexpected part count")
        for role, col, (a, b) in zip(roles, fields, parts):
            token = (raw[col] or "")[a:b]
            leaf, issues, changes = component(
                role,
                token,
                raw[uf],
                role_spec(role, spec, layout),
                layout,
                rules.get("missing", {}),
            )
            info["parts"][role] = dict(leaf, column=col, span=[a, b], token=token)
            info["issues"].extend(issues)
            info["changes"].extend(changes)
        info["issues"].extend(joint_checks(info["parts"], layout))
        if text(raw[uf]) != raw[uf] or raw[uf] != spec["target"]:
            if any(
                p.get("conversion")
                for r, p in info["parts"].items()
                if r not in ("percent", "denominator")
            ):
                info["changes"].append(
                    dict(field=uf, code="map_unit", after=spec["target"])
                )
    levels = {i["severity"] for i in info["issues"]}
    info["state"] = next(
        (s for s in ("exclude", "review", "missing") if s in levels), "candidate"
    )
    return info


def signature(item):
    return tuple(item["parts"][key]["exact"] for key in ROLES[item["kind"]])


def decide(entries, rules):
    """Apply copy precedence only to whole candidates, after all row and joint checks."""
    buckets = defaultdict(list)
    for item in entries:
        if item.get("kind") and not any(
            problem["field"] in rules["keys"]
            and problem["code"] in {"missing_key", "damaged_key", "outside_key_domain"}
            for problem in item["issues"]
        ):
            buckets[m.identity(item)].append(item)
    groups = []
    for copies in buckets.values():
        candidates = [x for x in copies if x["state"] == "candidate"]
        distinct = {signature(x) for x in candidates}
        chosen = None
        if len(distinct) == 1:
            chosen = min(candidates, key=lambda x: (len(x["issues"]), x["row"]))
        if len(copies) > 1:
            # Informational only. Never construct or publish a synthetic tuple.
            incomplete = [x for x in copies if x["state"] == "missing"]
            coverage = {
                key: [
                    c["row"]
                    for c in incomplete
                    if c["parts"].get(key, {}).get("exact") is not None
                ]
                for key in ROLES[copies[0]["kind"]]
            }
            groups.append(
                dict(
                    group=len(groups) + 1,
                    rows=[x["row"] for x in copies],
                    candidates=[x["row"] for x in candidates],
                    distinct=len(distinct),
                    chosen=chosen["row"] if chosen else None,
                    incomplete_coverage=coverage,
                    complementary_gaps=all(coverage.values()),
                )
            )
            for item in copies:
                item["group"] = len(groups)
        for item in candidates:
            if chosen is None:
                item["state"] = "conflict"
                item["issues"].append(
                    dict(
                        field=rules["value"],
                        code="different_bundles",
                        severity="review",
                    )
                )
            elif item is chosen:
                item["state"] = "keep"
            else:
                item["state"], item["same_as"] = "duplicate", chosen["row"]
    return groups


def outputs(entries, groups, rules):
    clean = []
    totals = Counter()
    metrics = defaultdict(Counter)
    problems, edits = defaultdict(Counter), defaultdict(Counter)
    for item in entries:
        state, metric = item["state"], item["metric"]
        require(state in ledger.STATES, "unresolved source row")
        totals[state] += 1
        metrics[metric][state] += 1
        for note in item["issues"]:
            problems[note["field"]][note["code"]] += 1
        for change in item["changes"]:
            edits[change["field"]][change["code"]] += 1
        if state == "keep":
            clean.append(
                {
                    **{k: item[k] for k in ("row", "locator", "key", "metric", "kind")},
                    "parts": {
                        name: {k: leaf[k] for k in ("value", "unit", "exact")}
                        for name, leaf in item["parts"].items()
                    },
                }
            )

    def breakdown(counter):
        return dict(
            rows=sum(counter.values()),
            **{state: counter[state] for state in ledger.STATES},
        )

    return clean, dict(
        states=breakdown(totals),
        metrics={key: breakdown(v) for key, v in metrics.items()},
        issues=problems,
        changes=edits,
        repeated_keys=len(groups),
        complementary_gaps=sum(g["complementary_gaps"] for g in groups),
        contradictory_keys=sum(g["distinct"] > 1 for g in groups),
        duplicate_keys=sum(
            len(g["candidates"]) > 1 and g["distinct"] == 1 for g in groups
        ),
        unit_column=rules["unit"],
        value_column=rules["value"],
    )


def crosscheck(rows, locators, entries, clean, groups, report):
    """Check coordinates, completeness, uniqueness and group mappings independently."""
    require(len(entries) == len(rows) == report["states"]["rows"], "source coverage")
    identities = set()
    by_row = {c["row"]: c for c in clean}
    require(len(by_row) == len(clean) == report["states"]["keep"], "result count")
    for i, item in enumerate(entries, 1):
        raw = rows[i - 1]
        require(
            item["row"] == i
            and item["raw"] == raw
            and item["locator"] == locators[i - 1],
            "source position mismatch",
        )
        for p in item["parts"].values():
            cell = raw[p["column"]] or ""
            a, b = p["span"]
            require(
                0 <= a <= b <= len(cell) and cell[a:b] == p["token"],
                "token span mismatch",
            )
        require((i in by_row) == (item["state"] == "keep"), "result membership")
        if i in by_row:
            key = m.identity(item)
            require(key not in identities, "repeated result key")
            identities.add(key)
            out = by_row[i]
            require(
                all(out[k] == item[k] for k in ("locator", "kind", "key", "metric")),
                "wrong result metadata",
            )
            require(set(out["parts"]) == set(ROLES[item["kind"]]), "missing role")
            for role, leaf in out["parts"].items():
                require(
                    all(
                        leaf[k] is not None and leaf[k] == item["parts"][role][k]
                        for k in ("exact", "unit", "value")
                    ),
                    "incomplete or mixed copy",
                )
        if item["state"] == "duplicate":
            anchor = entries[item["same_as"] - 1]
            require(
                anchor["state"] == "keep"
                and m.identity(anchor) == m.identity(item)
                and signature(anchor) == signature(item),
                "wrong representative",
            )
    for group in groups:
        kept = [i for i in group["rows"] if i in by_row]
        require(
            kept == ([group["chosen"]] if group["chosen"] else []), "group mismatch"
        )
        require(len(kept) == int(group["distinct"] == 1), "wrong group decision")
    for state in ledger.STATES:
        count = sum(item["state"] == state for item in entries)
        require(
            count
            == report["states"][state]
            == sum(metric[state] for metric in report["metrics"].values()),
            "wrong disposition total",
        )


def classify(rows, locators, plan):
    names = validate(plan)
    require(isinstance(rows, list) and rows, "empty or malformed table")
    if locators is None:
        locators = ["/" + str(i) for i in range(len(rows))]
    require(
        len(set(locators)) == len(locators) == len(rows), "duplicate or missing locator"
    )
    entries = []
    for i, (raw, loc) in enumerate(zip(rows, locators), 1):
        require(
            isinstance(raw, dict) and all(k in raw for k in names),
            f"missing declared column at record {i}",
        )
        require(
            all(v is None or isinstance(v, str) for v in raw.values()),
            f"expected a flat text or numeric table at record {i}",
        )
        entries.append(inspect_row(raw, i, loc, plan))
    groups = decide(entries, plan["table"])
    clean, report = outputs(entries, groups, plan["table"])
    crosscheck(rows, locators, entries, clean, groups, report)
    return entries, clean, groups, report


def assemble(source, ext, policy):
    plan = parse(policy)
    validate(plan)
    require(ext in wide.FORMATS, "use .csv, .tsv or .json")
    rows, locators = ledger.read_rows(source, ext, plan["table"])
    entries, clean, groups, report = classify(rows, locators, plan)
    files = {
        "inputs/source" + ext: source,
        "inputs/plan.json": policy,
        "clean.json": encoded(clean),
        "report.json": encoded(report, pretty=True),
        "audit/groups.json": encoded(groups),
        "audit/cells.jsonl": b"".join(encoded(e) for e in entries),
    }
    for name in ("bundles.py", "measure.py", "ledger.py", "wide.py"):
        files["audit/code/" + name] = Path(__file__).with_name(name).read_bytes()
    files["manifest.json"] = encoded(
        dict(version=VERSION, files={k: ledger.digest(v) for k, v in files.items()}),
        pretty=True,
    )
    return files, report


def verify(folder, source, ext, policy):
    folder = wide.ordinary(folder)
    files, report = assemble(source, ext, policy)
    require(wide.inventory(folder) == set(files), "unexpected file set")
    for key, expected in files.items():
        require(wide.read_file(folder / key) == expected, "replay mismatch in " + key)
    return report


def run(folder, source, ext, policy):
    root = wide.ordinary(folder)
    require(not root.exists(), "destination already exists")
    files, report = assemble(source, ext, policy)
    root.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=root.parent) as scratch:
        stage = Path(scratch) / "bundle"
        for key, blob in files.items():
            path = stage / key
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(blob)
        del files
        require(verify(stage, source, ext, policy) == report, "failed readback")
        require(not wide.ordinary(root).exists(), "destination appeared during write")
        stage.rename(root)
    return report


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("action", choices=("run", "check"))
    cli.add_argument("table", type=Path)
    cli.add_argument("plan", type=Path)
    cli.add_argument("folder", type=Path)
    args = cli.parse_args(argv)
    try:
        operation = run if args.action == "run" else verify
        report = operation(
            args.folder,
            wide.read_file(args.table),
            args.table.suffix.lower(),
            wide.read_file(args.plan),
        )
        print(encoded(report["states"]).decode().strip())
        return 0
    except (OSError, csv.Error, ValueError, RecursionError, RuntimeError) as exc:
        print(f"bundle check failed: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
