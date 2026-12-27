"""Reversible, evidence-scoped repairs. Reconcile both versions before exporting any values."""

from __future__ import annotations

import argparse
from collections import Counter
import csv
from dataclasses import dataclass
import json
from pathlib import Path
import re
import sys
import tempfile

import ledger
from ledger import encoded, parse
import wide
from measure import InputError, only, require, text, validate

VERSION = "1.2.0"
ENTITIES = {
    "&lt;": "<",
    "&gt;": ">",
    "&minus;": "−",
    "&nbsp;": "\u00a0",
    "&le;": "≤",
    "&ge;": "≥",
    "&micro;": "µ",
    "&mu;": "μ",
    "&deg;": "°",
}


def repair(v, recipe, *, measurement=True):
    """Only invertible storage operations. No numerical substitution or inference."""
    require(
        isinstance(v, str) and text(v) and "\ufffd" not in v,
        "cannot repair blank or lost text",
    )
    require(
        isinstance(recipe, dict) and len(recipe) == 1,
        "give exactly one inverse operation",
    )
    op, arg = next(iter(recipe.items()))
    require(
        isinstance(arg, str) and arg,
        "supply the documented encoding, entity or footnote",
    )
    if op == "utf8_as":
        require(
            arg in ("cp1252", "latin-1", "gb18030"), "unsupported mistaken decoding"
        )
        try:
            fixed = v.encode(arg, "strict").decode("utf8", "strict")
            prior = fixed.encode("utf8").decode(arg, "strict")
        except UnicodeError as e:
            raise InputError("not a reversible encoding error") from e
    elif op == "entity":
        require(
            arg in ENTITIES and v.count(arg) == 1,
            "expected one specific escaped symbol",
        )
        start = v.index(arg)
        fixed = v.replace(arg, ENTITIES[arg])
        prior = fixed[:start] + arg + fixed[start + 1 :]
    elif op == "note":
        require(
            measurement and re.fullmatch(r"(?:[†‡*]{1,3}|\[[0-9]{1,3}\])", arg),
            "only supported footnote marks on measurements",
        )
        require(v.endswith(arg), "documented annotation not found at end")
        fixed = v[: -len(arg)]
        prior = fixed + arg
    else:
        raise InputError("unrecognized repair operation")
    require(
        prior == v
        and fixed != v
        and text(fixed)
        and "\ufffd" not in fixed
        and "\x00" not in fixed,
        "lossy, empty or ineffective repair",
    )
    return fixed


@dataclass
class Sheet:
    data: list
    lines: list | None
    measures: dict
    units: set

    def location(self, i):
        return self.lines[i] if self.lines else f"/{i}"


def originals(mode, policy, sources):
    if mode == "long":
        require(set(sources) == {"main"}, "long mode requires main=TABLE")
        rules = parse(policy)
        validate(rules)
        ext, raw = sources["main"]
        rows, lines, _ = wide.table_rows(raw, ext, rules)
        return rules, {
            "main": Sheet(
                rows,
                lines,
                {
                    rules["value"]: set(rules["keys"])
                    | {
                        rules[k]
                        for k in ("unit", "metric", "flag", "source")
                        if k in rules
                    }
                },
                {rules["unit"]},
            )
        }
    require(mode == "wide", "expected long or wide")
    rules, targets, specs = wide.settings(policy)
    require(
        set(sources) == {spec["id"] for spec in specs},
        "supply every planned sheet exactly once",
    )
    tables = {}
    for spec in specs:
        k = spec["id"]
        t = wide.prepare(spec, targets, *sources[k])
        columns = {
            c: {b["column"] for b in mapping.values() if "column" in b}
            for c, mapping in t.bindings.items()
        }
        unit_sources = {
            m[rules["unit"]]["column"]
            for m in t.bindings.values()
            if "column" in m[rules["unit"]]
        }
        other_sources = {
            b["column"]
            for m in t.bindings.values()
            for name, b in m.items()
            if name != rules["unit"] and "column" in b
        }
        tables[k] = Sheet(t.rows, t.lines, columns, unit_sources - other_sources)
    return rules, tables


def apply(sheets, instructions):
    """Match immutable originals. A later rule must never see a previous edit."""
    require(isinstance(instructions, list), "expected a list of repair instructions")
    after = {k: [dict(r) for r in t.data] for k, t in sheets.items()}
    history, ids = {}, set()
    for spec in instructions:
        names = "id table field where undo expect basis"
        only(spec, names, "repair")
        require(set(spec) == set(names.split()), "incomplete repair")
        name, key, field, match, count = (
            spec[k] for k in ("id", "table", "field", "where", "expect")
        )
        require(
            all(wide.label(v) for v in (name, key, field, spec["basis"]))
            and name not in ids,
            "supply a unique rule ID and a documented source",
        )
        ids.add(name)
        require(
            key in sheets and type(count) is int and count > 0,
            "invalid table or expected count",
        )
        t = sheets[key]
        require(
            field in t.measures or field in t.units,
            "only measurement and dedicated unit cells can change",
        )
        require(
            isinstance(match, dict)
            and match
            and match.keys() <= t.data[0].keys()
            and all(isinstance(v, str) for v in match.values()),
            "scope by one or more literal source fields",
        )
        indices = [
            i for i, r in enumerate(t.data) if all(r[k] == v for k, v in match.items())
        ]
        require(
            len(indices) == count,
            f"{name} matched {len(indices)} records, expected {count}",
        )
        for i in indices:
            ref = wide.pointer(key, i, field)
            require(ref not in history, "two rules target " + ref)
            v = t.data[i][field]
            fixed = repair(v, spec["undo"], measurement=field in t.measures)
            after[key][i][field] = fixed
            history[ref] = dict(
                cell=ref,
                location=t.location(i),
                before=v,
                after=fixed,
                rule=name,
                basis=spec["basis"],
                undo=spec["undo"],
            )
    # Independently restore the original parsed cells from the patch trail.
    for k, t in sheets.items():
        for i, r in enumerate(t.data):
            for f, v in r.items():
                event = history.get(wide.pointer(k, i, f))
                current = after[k][i][f]
                if event:
                    require(event["after"] == current, "unexpected repair target")
                    current = event["before"]
                require(current == v, "original fields cannot be restored")
    return after, history


def views(mode, policy, sources, rules, data):
    """Remap both versions under identical rules. Never patch an already selected result."""
    tables = []
    if mode == "wide":
        _, targets, specs = wide.settings(policy)
        for spec in specs:
            name = spec["id"]
            table = wide.prepare(spec, targets, *sources[name])
            table.rows = data[name]
            tables.append(table)
        flat = [r for t in tables for r in t.expand(rules)]
    else:
        flat = data["main"]
    artifacts = ledger.artifacts(encoded(flat), ".json", encoded(rules, pretty=True))
    entries = [parse(line) for line in artifacts["ledger.jsonl"].splitlines()]
    stats = parse(artifacts["report.json"])
    if tables:
        _, columns = wide.reverse(tables, rules, entries, stats)
        refs = [e["source"] for e in entries]
    else:
        columns = None
        refs = [wide.pointer("main", i, rules["value"]) for i in range(len(entries))]
    keyed = {}
    for e, ref in zip(entries, refs, strict=True):
        selected = e.get("same_as", e["row"] if e["state"] == "keep" else None)
        keyed[ref] = dict(
            row=e["row"],
            source_id=e["raw"].get(rules.get("source")),
            raw_unit=e["raw"][rules["unit"]],
            raw_metric=e["raw"][rules["metric"]],
            metric=e["metric"],
            key=e["key"],
            state=e["state"],
            unit=e["unit"],
            issues=[x["code"] for x in e["issues"]],
            missing=[x["reason"] for x in e["issues"] if x["code"] == "missing_value"],
            representative=refs[selected - 1] if selected else None,
            group=e.get("group"),
            normalizations=e.get("changes", []),
            value=e["value"] if e["state"] == "keep" else None,
            exact=e["exact"] if e["state"] == "keep" else None,
        )
    require(len(keyed) == stats["observations"], "non-unique source coordinate")
    return keyed, stats, artifacts, columns


def compare(sheets, data, history, old, new, prior_stats, stats):
    results = []
    impacts = Counter()
    transitions = Counter()
    touched = set()
    for name, sheet in sheets.items():
        for i, row in enumerate(sheet.data):
            for field, bindings in sheet.measures.items():
                cell = wide.pointer(name, i, field)
                require(cell in old and cell in new, "lost source cell " + cell)
                links = sorted(
                    wide.pointer(name, i, b)
                    for b in (bindings | {field})
                    if wide.pointer(name, i, b) in history
                )
                touched.update(links)
                before, after = old[cell], new[cell]
                require(
                    before["row"] == after["row"]
                    and before["source_id"] == after["source_id"],
                    "physical identity changed",
                )
                # Ordinal duplicate group numbers can change for unrelated observations.
                prior = {
                    k: before[k]
                    for k in (
                        "state",
                        "value",
                        "unit",
                        "exact",
                        "representative",
                        "issues",
                        "missing",
                    )
                }
                changed = any(after[k] != v for k, v in prior.items())
                impact = "direct" if links else "indirect" if changed else "unchanged"
                impacts[impact] += 1
                transitions[before["state"] + " -> " + after["state"]] += 1
                after = {
                    **after,
                    "raw_unit": before["raw_unit"],
                    "raw_metric": before["raw_metric"],
                }
                results.append(
                    dict(
                        cell=cell,
                        table=name,
                        record=i + 1,
                        location=sheet.location(i),
                        field=field,
                        raw=row[field],
                        input=data[name][i][field],
                        repairs=links,
                        prior=prior,
                        impact=impact,
                        decision_changed=changed,
                        **after,
                    )
                )
    require(
        touched == set(history), "one or more repairs have no dependent observation"
    )
    require(
        len(results) == len(new) == len(old) == len({r["cell"] for r in results}),
        "cell coverage mismatch",
    )
    for label, report in [("prior", prior_stats), ("current", stats)]:
        actual = Counter(
            (r["prior"] if label == "prior" else r)["state"] for r in results
        )
        require(actual == Counter(report["actions"]), "outcome count disagreement")
    require(
        sum(x["value"] is not None for x in results) == stats["actions"]["keep"],
        "values leaked",
    )
    return results, dict(
        physical_repairs=len(history),
        observations=len(results),
        impacts=impacts,
        decision_changes=sum(r["decision_changed"] for r in results),
        transitions=transitions,
        before=prior_stats["actions"],
        after=stats["actions"],
        has_usable_values=stats["has_usable_values"],
    )


def assemble(mode, policy, sources, instructions, runtime=None):
    rules, sheets = originals(mode, policy, sources)
    specs = json.loads(
        instructions.decode("utf-8-sig"),
        object_pairs_hook=ledger.no_repeats,
        parse_constant=ledger.nonfinite,
    )
    corrected, history = apply(sheets, specs)
    initial = {k: t.data for k, t in sheets.items()}
    current, stats, audit, columns = views(mode, policy, sources, rules, corrected)
    original, baseline = (
        views(mode, policy, sources, rules, initial)[:2]
        if history
        else (current, stats)
    )
    cells, summary = compare(
        sheets, corrected, history, original, current, baseline, stats
    )
    meta = ledger.manifest(audit)
    if runtime is not None:
        meta["runtime"] = runtime
    files = {
        "policy.json": policy,
        "repairs.json": instructions,
        "changes.json": encoded(list(history.values()), pretty=True),
        "cells.json": encoded(cells, pretty=True),
        "impact.json": encoded(summary, pretty=True),
        "baseline.json": encoded(baseline, pretty=True),
        "audit/manifest.json": encoded(meta, pretty=True),
    }
    if columns is not None:
        files["columns.json"] = encoded(columns, pretty=True)
    files.update({"audit/" + k: v for k, v in audit.items()})
    inventory = {}
    for i, k in enumerate(sheets, 1):
        ext, blob = sources[k]
        name = f"inputs/{i:03d}{ext}"
        files[name] = blob
        inventory[k] = name
    for name in ("wide.py", "transcript.py"):
        files["audit/code/" + name] = Path(__file__).with_name(name).read_bytes()
    manifest = dict(
        version=VERSION,
        mode=mode,
        sources=inventory,
        files={k: ledger.digest(v) for k, v in files.items()},
    )
    files["manifest.json"] = encoded(manifest, pretty=True)
    return files, summary


def verify(root, mode, policy, sources, instructions):
    """Replay using trusted code and independently supplied files, never stored script paths."""
    root = wide.ordinary(root)
    actual = wide.inventory(root)
    saved = parse(wide.read_file(root / "audit/manifest.json"))
    require(isinstance(saved, dict), "unreadable runtime information")
    runtime = saved.get("runtime")
    require(isinstance(runtime, str) and 0 < len(runtime) < 120, "invalid runtime")
    files, report = assemble(mode, policy, sources, instructions, runtime)
    require(set(files) == actual, "unexpected file set")
    for name, expected in files.items():
        require(wide.read_file(root / name) == expected, "replay mismatch in " + name)
    return report


def run(root, mode, policy, sources, instructions):
    root = wide.ordinary(root)
    require(not root.exists(), "destination already exists")
    files, report = assemble(mode, policy, sources, instructions)
    root.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=root.parent) as tmp:
        out = Path(tmp) / "bundle"
        for name, v in files.items():
            p = out / name
            p.parent.mkdir(exist_ok=True, parents=True)
            p.write_bytes(v)
        del files
        require(
            report == verify(out, mode, policy, sources, instructions),
            "readback mismatch",
        )
        require(not wide.ordinary(root).exists(), "destination appeared during write")
        out.rename(root)
    return report


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("action", choices=("run", "check"))
    cli.add_argument("mode", choices=("long", "wide"))
    cli.add_argument("policy", help="The original rules file or wide-table plan")
    cli.add_argument("directory", type=Path)
    cli.add_argument("tables", nargs="+", metavar="ID=FILE")
    cli.add_argument(
        "--repairs", help="JSON array of documented reversible edits. Empty by default."
    )
    args = cli.parse_args(argv)
    try:
        op = run if args.action == "run" else verify
        result = op(
            args.directory,
            args.mode,
            wide.read_file(args.policy),
            wide.supplied(args.tables),
            wide.read_file(args.repairs) if args.repairs else b"[]",
        )
        print(encoded(result, pretty=True).decode(), end="")
        return 0
    except (
        ValueError,
        OSError,
        csv.Error,
        TypeError,
        RecursionError,
        OverflowError,
    ) as exc:
        print(
            "Stopped:",
            str(exc) if isinstance(exc, InputError) else type(exc).__name__,
            file=sys.stderr,
        )
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
