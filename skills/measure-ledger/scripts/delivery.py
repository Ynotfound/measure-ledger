"""Check the rows actually delivered in a JSON result against a replayed cells.json."""

from __future__ import annotations

import argparse
from collections import Counter
from decimal import Decimal
import json
from pathlib import Path
import re
import sys

import ledger
from measure import InputError, only, require
import wide

ABSENT = object()


def load(data):
    return json.loads(
        data.decode("utf-8-sig"),
        object_pairs_hook=ledger.no_repeats,
        parse_float=Decimal,
        parse_constant=ledger.nonfinite,
    )


def tokens(path, *, root=False):
    require(
        isinstance(path, str)
        and (path.startswith("/") or (root and not path))
        and not re.search(r"~(?![01])", path),
        "use JSON Pointers relative to the specified object",
    )
    return [t.replace("~1", "/").replace("~0", "~") for t in path.split("/")[1:]]


def get(value, path):
    for part in tokens(path, root=True):
        if isinstance(value, dict) and part in value:
            value = value[part]
        elif (
            isinstance(value, list)
            and re.fullmatch(r"(?:0|[1-9][0-9]{0,9})", part)
            and int(part) < len(value)
        ):
            value = value[int(part)]
        else:
            return ABSENT
    return value


def same(expected, actual):
    if type(expected) is not type(actual):
        return False
    if isinstance(expected, list):
        return len(expected) == len(actual) and all(
            same(a, b) for a, b in zip(expected, actual)
        )
    if isinstance(expected, dict):
        return expected.keys() == actual.keys() and all(
            same(v, actual[k]) for k, v in expected.items()
        )
    return expected == actual


def validate(plan):
    only(plan, "rows id take fields ordered value_type states counts", "delivery check")
    require("rows" in plan, "specify a pointer to the delivered array")
    tokens(plan["rows"], root=True)
    source, take, fields = plan.get("id"), plan.get("take"), plan.get("fields")
    require(
        source in ("cell", "source_id") and take in ("all", "kept"),
        "select cell/source_id and all/kept",
    )
    require(type(plan.get("ordered", False)) is bool, "ordered must be true or false")
    require(
        plan.get("value_type", "text") in ("text", "number"),
        "select text or number for the value",
    )
    required = {"/" + source, "/value", "/unit"}
    if take == "all":
        required.add("/state")
    require(
        isinstance(fields, dict) and required <= fields.keys(),
        "map identity, value, unit and (for all) state",
    )
    counts = plan.get("counts", {})
    require(
        isinstance(counts, dict)
        and set(counts) <= {"observations", "delivered", *ledger.STATES},
        "map only documented count names",
    )
    for group in (fields, counts):
        for src, dest in group.items():
            if group is fields:
                tokens(src)
            tokens(dest)
        require(len(set(group.values())) == len(group), "repeated destination")
    states = plan.get("states", {})
    require(
        isinstance(states, dict)
        and set(states) <= set(ledger.STATES)
        and all(wide.label(k) for k in states.values()),
        "invalid state translations",
    )
    require(
        len({states.get(s, s) for s in ledger.STATES}) == len(ledger.STATES),
        "state translation collision",
    )


def compare(cells, result, plan, *, limit=25):
    validate(plan)
    require(
        isinstance(cells, list)
        and cells
        and all(
            isinstance(r, dict)
            and r.get("state") in ledger.STATES
            and "value" in r
            and (r["value"] is not None) == (r["state"] == "keep")
            for r in cells
        ),
        "supply the unedited cells.json after replay",
    )
    require(type(limit) is int and limit >= 0, "invalid example limit")
    fields = plan["fields"]
    source = plan["id"]
    identity = fields["/" + source]
    selection = [r for r in cells if plan["take"] == "all" or r["state"] == "keep"]
    expected = {}
    for r in selection:
        key = r.get(source)
        require(
            wide.label(key) and key not in expected,
            "need nonempty unique selected IDs, try cell",
        )
        expected[key] = r
        for path in fields:
            require(get(r, path) is not ABSENT, "unavailable reference field " + path)
    rows = get(result, plan["rows"])
    require(isinstance(rows, list), "delivered array missing or wrong type")
    problems = Counter()
    examples = []

    def error(reason, *, position=None, cell=None, path=None):
        problems[reason] += 1
        if len(examples) < limit:
            examples.append(
                dict(reason=reason, position=position, cell=cell, path=path)
            )

    seen = set()
    order = list(expected)
    for i, row in enumerate(rows):
        key = get(row, identity)
        if not isinstance(row, dict) or not isinstance(key, str) or key not in expected:
            error("unexpected_id", position=i, path=identity)
            continue
        ref = expected[key]
        cell = ref["cell"]
        if key in seen:
            error("duplicate_id", position=i, cell=cell, path=identity)
            continue
        seen.add(key)
        if plan.get("ordered") and (i >= len(order) or order[i] != key):
            error("order", position=i, cell=cell, path=identity)
        for name, path in fields.items():
            want, actual = get(ref, name), get(row, path)
            if name == "/state":
                want = plan.get("states", {}).get(want, want)
            if actual is ABSENT:
                error("missing_field", position=i, cell=cell, path=path)
            elif (
                name == "/value"
                and plan.get("value_type") == "number"
                and want is not None
            ):
                if type(actual) not in (int, Decimal) or Decimal(want) != actual:
                    error("numeric_value", position=i, cell=cell, path=path)
            elif not same(want, actual):
                error("field_mismatch", position=i, cell=cell, path=path)
    for key in expected.keys():
        if key not in seen:
            error("absent_id", cell=expected[key]["cell"], path=identity)
    totals = Counter(r["state"] for r in cells)
    totals.update(observations=len(cells), delivered=len(rows))
    for key, path in plan.get("counts", {}).items():
        n = get(result, path)
        if type(n) is not int or n != totals[key]:
            error("report_count", path=path)
    return dict(
        matches=not problems,
        expected_rows=len(expected),
        actual_rows=len(rows),
        fields_checked=fields,
        counts_checked=plan.get("counts", {}),
        errors=dict(problems),
        examples=examples,
        omitted_examples=sum(problems.values()) - len(examples),
    )


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    for k in ("cells", "result", "plan"):
        cli.add_argument(k, type=Path)
    args = cli.parse_args(argv)
    try:
        report = compare(
            *(load(wide.read_file(f)) for f in (args.cells, args.result, args.plan))
        )
        print(ledger.encoded(report, pretty=True).decode(), end="")
        return 0 if report["matches"] else 1
    except (
        ValueError,
        OSError,
        TypeError,
        RecursionError,
        OverflowError,
        ArithmeticError,
    ) as exc:
        print(
            "Stopped:",
            str(exc) if isinstance(exc, InputError) else type(exc).__name__,
            file=sys.stderr,
        )
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
