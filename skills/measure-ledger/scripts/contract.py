"""Inspect a case without dumping measurements. Check a case-specific result and source coverage."""

from __future__ import annotations

from collections import Counter
import argparse
import json
from pathlib import Path
import sys

from ledger import encoded
from measure import require, InputError


def outline(value, depth=0):
    if isinstance(value, dict):
        if depth >= 3:
            return {"object_keys": list(value)[:32], "more": max(0, len(value) - 32)}
        return {k: outline(v, depth + 1) for k, v in list(value.items())[:48]}
    if isinstance(value, list):
        return {
            "n": len(value),
            "first": outline(value[0], depth + 1) if value and depth < 4 else None,
        }
    return type(value).__name__


def names_from(decl):
    if not isinstance(decl, list):
        return None
    fields = [item.get("name") if isinstance(item, dict) else item for item in decl]
    if fields and all(isinstance(k, str) and k for k in fields):
        return fields
    return None


def required_fields(contract):
    """Read common layouts. Ask for the actual list when prose is ambiguous."""
    if isinstance(contract, list):
        return names_from(contract)
    if not isinstance(contract, dict) or not contract:
        return None
    fields = []
    for name in (
        "required_fields",
        "required_keys",
        "required_top_level_keys",
        "required_top_level_fields",
        "required",
        "fields",
    ):
        if name not in contract:
            continue
        names = names_from(contract[name])
        if names is None and name == "fields" and isinstance(contract[name], dict):
            names = list(contract[name])
        if not names:
            return None
        fields.extend(names)
    if fields:
        return list(dict.fromkeys(fields))
    if isinstance(contract.get("properties"), dict):
        return list(contract["properties"])
    special = {
        "type",
        "schema",
        "description",
        "format",
        "notes",
        "example",
        "output",
        "artifacts",
        "files",
        "result.json",
    }
    if set(contract) & special:
        return None
    return list(contract)


def coverage(expected, actual):
    """Compare source coordinates as multisets. Allow repeated labels if explicitly expected."""

    def bag(keys):
        require(isinstance(keys, list) and keys, "coverage requires a non-empty coordinate list")

        def valid(k):
            if isinstance(k, (list, dict)):
                return bool(k) and all(
                    valid(v) for v in (k.values() if isinstance(k, dict) else k)
                )
            return type(k) is int or (isinstance(k, str) and bool(k.strip()))

        require(all(valid(k) for k in keys), "missing or ambiguous source coordinate")
        return Counter(encoded(k) for k in keys)

    left, right = bag(expected), bag(actual)

    def detail(diff):
        return [{"coordinate": json.loads(k), "count": n} for k, n in diff.items()]

    return {
        "matches": left == right,
        "expected": len(expected),
        "observed": len(actual),
        "absent": detail(left - right),
        "unexpected": detail(right - left),
    }


def check(case, result, fields=None):
    require(
        isinstance(case, dict)
        and (
            type(case.get("case_id")) is int
            or (isinstance(case.get("case_id"), str) and case["case_id"].strip())
        ),
        "need an integer or text case_id",
    )
    require(
        isinstance(result, dict) and "case_id" in result,
        "need a result object containing case_id",
    )
    require(encoded(result["case_id"]) == encoded(case["case_id"]), "case_id mismatch")
    auto = required_fields(case.get("output_contract"))
    if fields is not None:
        require(
            names_from(fields) == fields and fields, "provide an explicit list of field names"
        )
        needed = list(dict.fromkeys([*(auto or []), *fields]))
    else:
        needed = auto
    require(needed, "inspect output_contract and supply exact top-level keys with --fields")
    missing = sorted(set(needed) - result.keys())
    require(not missing, "omitted fields: " + ", ".join(missing))
    return {
        "case_id_matches": True,
        "top_level_fields_checked": needed,
        "empty_fields_to_inspect": [k for k in needed if result[k] in ("", None, [], {})],
        "scope": "Presence only. Inspect field types, semantics, counts and referenced artifacts separately.",
    }


def document(path):
    # JSON decimals and strings must not silently coalesce when comparing IDs.
    from ledger import no_repeats, nonfinite

    return json.loads(
        path.read_bytes().decode("utf-8-sig"),
        object_pairs_hook=no_repeats,
        parse_constant=nonfinite,
    )


def main(args=None):
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest="action", required=True)
    sub.add_parser("inspect").add_argument("case", type=Path)
    validate = sub.add_parser("check")
    validate.add_argument("case", type=Path)
    validate.add_argument("result", type=Path)
    validate.add_argument("--fields", nargs="+")
    balance = sub.add_parser("coverage")
    balance.add_argument("expected", type=Path)
    balance.add_argument("observed", type=Path)
    a = cli.parse_args(args)
    try:
        if a.action == "coverage":
            result = coverage(document(a.expected), document(a.observed))
        else:
            case = document(a.case)
            require(isinstance(case, dict), "case must be an object")
            if a.action == "inspect":
                result = {
                    "layout": outline(case),
                    "fields_hint": required_fields(case.get("output_contract")),
                }
            else:
                result = check(case, document(a.result), a.fields)
        print(encoded(result, pretty=True).decode(), end="")
        return 0 if result.get("matches", True) else 1
    except (OSError, ValueError, RecursionError, TypeError) as e:
        print(
            "Stopped:", str(e) if isinstance(e, InputError) else type(e).__name__, file=sys.stderr
        )
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
