"""Project nested JSON tables by explicit paths. Verify against the original case, not just the flattened copy."""

from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import platform
import sys
import tempfile

from delivery import ABSENT, get, tokens
import ledger
from ledger import encoded
from measure import InputError, only, require
import transcript
import wide

VERSION = "1.0.0"


class Numeric(str):
    """Original number lexeme. Avoid converting identifiers, decimals or exponents to float."""


def decode(blob):
    return json.loads(
        blob.decode("utf-8-sig"),
        object_pairs_hook=ledger.no_repeats,
        parse_int=Numeric,
        parse_float=Numeric,
        parse_constant=ledger.nonfinite,
    )


def kind(v):
    if v is ABSENT:
        return "absent"
    return {
        Numeric: "number",
        str: "text",
        bool: "boolean",
        type(None): "null",
        dict: "object",
        list: "array",
    }[type(v)]


def pointer(key):
    return "/" + str(key).replace("~", "~0").replace("/", "~1")


def fetch(obj, path, *, root=False):
    require(type(path) is str, "a JSON Pointer must be text")
    tokens(path, root=root)
    require("\x00" not in path and "\ufffd" not in path, "damaged JSON Pointer")
    value = get(obj, path)
    require(value is not ABSENT, "source path not found: " + path)
    return value


def layout(blob, path):
    rows = fetch(decode(blob), path, root=True)
    require(isinstance(rows, list) and rows, "choose a nonempty array of records")
    shapes = Counter(kind(r) for r in rows)
    widths = Counter()
    fields = {}
    for row in rows:
        if isinstance(row, dict):
            for key, v in row.items():
                fields.setdefault(pointer(key), Counter())[kind(v)] += 1
        elif isinstance(row, list):
            widths[len(row)] += 1
    for line in fields.values():
        missing = len(rows) - sum(line.values())
        if missing:
            line["absent"] = missing
    return dict(records=len(rows), kinds=shapes, widths=widths, fields=fields)


def columns(doc, sheet):
    only(sheet, "basis rows fields headers absent_as_null", "projection")
    basis = sheet.get("basis")
    require(type(basis) is str and wide.label(basis), "cite a source for the mapping")
    fields = sheet.get("fields")
    require(isinstance(fields, dict) and fields, "map at least one column")
    optional = sheet.get("absent_as_null", [])
    require(
        isinstance(optional, list)
        and all(type(x) is str for x in optional)
        and len(set(optional)) == len(optional)
        and set(optional) <= fields.keys(),
        "absent_as_null must name unique projected columns",
    )
    matrix = "headers" in sheet
    if matrix:
        require(not optional, "ragged matrices are never padded")
        header = fetch(doc, sheet["headers"])
        require(
            isinstance(header, list)
            and header
            and all(type(x) is str and wide.label(x) for x in header)
            and len(header) == len(set(header)),
            "need unique, intact text headers",
        )
        index = {v: i for i, v in enumerate(header)}
    paths = {}
    for name, token in fields.items():
        require(
            wide.label(name) and type(token) is str, "map a column to a text path or header"
        )
        if matrix:
            require(token in index, "unknown matrix header: " + token)
            paths[name] = pointer(index[token])
        else:
            tokens(token)
            require("\x00" not in token and "\ufffd" not in token, "damaged column path")
            paths[name] = token
    require(len(set(paths.values())) == len(paths), "source field mapped more than once")
    return paths, set(optional), header if matrix else None


def member(row, path):
    # Only an absent final object member may be treated as an explicit omission.
    # Missing parents and invalid array offsets indicate a structural problem.
    parent, _, leaf = path.rpartition("/")
    base = fetch(row, parent, root=True)
    require(isinstance(base, (dict, list)), "non-container along column path: " + path)
    if isinstance(base, list):
        return fetch(base, "/" + leaf)
    return get(base, "/" + leaf)


def project(doc, mapping):
    require(isinstance(mapping, dict) and mapping, "provide one mapping per input table")
    sources, summaries, lineage = {}, {}, {}
    used = set()
    for table, sheet in mapping.items():
        wide.alias(table)
        paths, optional, header = columns(doc, sheet)
        at = sheet.get("rows")
        data = fetch(doc, at, root=True)
        require(isinstance(data, list) and data, "empty or non-list rows in " + table)
        require(at not in used, "the same table cannot be projected twice")
        used.add(at)
        flat, leftover, counts = [], Counter(), {k: Counter() for k in paths}
        heads = {tokens(path)[0] for path in paths.values()}
        for i, row in enumerate(data):
            pos = at + pointer(i)
            if header is None:
                require(isinstance(row, dict), "expected an object at " + pos)
                leftover.update(k for k in row if k not in heads)
            else:
                require(
                    isinstance(row, list) and len(row) == len(header), "wrong width at " + pos
                )
                leftover.update(key for key in header if key not in sheet["fields"].values())
            result = {}
            for col, path in paths.items():
                v = member(row, path)
                ref = pos + path
                require(v is not ABSENT or col in optional, "required field missing at " + ref)
                tag = kind(v)
                require(
                    tag in ("number", "text", "null", "absent"),
                    "expected a scalar measurement or label at " + ref,
                )
                require(not isinstance(v, str) or "\x00" not in v, "embedded null at " + ref)
                counts[col][tag] += 1
                result[col] = None if v is ABSENT else v
                origin = dict(
                    cell=wide.pointer(table, i, col), pointer=ref, kind=tag, raw=result[col]
                )
                if header is not None:
                    origin["header"] = sheet["headers"] + path
                if tag == "absent":
                    origin["action"] = "mapped_to_null_by_rule"
                lineage[origin["cell"]] = origin
            flat.append(result)
        for col in optional:
            require(counts[col]["absent"] < len(data), "field absent throughout: " + col)
        sources[table] = (".json", encoded(flat))
        summaries[table] = dict(
            records=len(flat), types=counts, unmapped_top_level=leftover, basis=sheet["basis"]
        )
    return sources, summaries, lineage


def build(mode, original, mapping, policy, repairs, runtime):
    doc = decode(original)
    sources, tabs, fields = project(doc, decode(mapping))
    files, analysis = transcript.assemble(mode, policy, sources, repairs, runtime)
    cells = ledger.parse(files["cells.json"])
    linked = []
    for rec in cells:
        src = fields[rec["cell"]]
        require(src["raw"] == rec["raw"], "source changed before cleaning")
        owner = rec["representative"]
        linked.append(
            dict(
                **src,
                state=rec["state"],
                impact=rec["impact"],
                value=rec["value"],
                unit=rec["unit"],
                accountable_to=fields[owner]["pointer"] if owner else None,
                repair_inputs=[fields[k]["pointer"] for k in rec["repairs"]],
            )
        )
    require(len(linked) == analysis["observations"], "lineage size mismatch")
    require(
        len({r["pointer"] for r in linked}) == len(linked),
        "a measurement pointer was reused across sheets",
    )
    info = dict(
        version=VERSION,
        source_sha256=ledger.digest(original),
        tables=tabs,
        measurements=len(linked),
        fields=len(fields),
        states=Counter(x["state"] for x in linked),
    )
    extra = {
        "bindings.json": mapping,
        "sources.json": encoded(info, pretty=True),
        "fields.jsonl": b"".join(encoded(item) for item in fields.values()),
        "observations.jsonl": b"".join(encoded(item) for item in linked),
        "audit/code/sourceview.py": Path(__file__).read_bytes(),
        "audit/code/delivery.py": Path(__file__).with_name("delivery.py").read_bytes(),
    }
    files.update(extra)
    manifest = ledger.parse(files["manifest.json"])
    manifest["sourceview"] = VERSION
    manifest["files"].update({name: ledger.digest(blob) for name, blob in extra.items()})
    files["manifest.json"] = encoded(manifest, pretty=True)
    return files, info


def check(root, *data):
    root = wide.ordinary(root)
    actual = wide.inventory(root)
    meta = ledger.parse(wide.read_file(root / "audit/manifest.json"))
    runtime = meta.get("runtime") if isinstance(meta, dict) else None
    require(isinstance(runtime, str) and 0 < len(runtime) < 120, "invalid runtime")
    files, report = build(*data, runtime)
    require(actual == set(files), "unexpected file set")
    for name, blob in files.items():
        require(wide.read_file(root / name) == blob, "replay mismatch in " + name)
    return report


def run(root, *data):
    root = wide.ordinary(root)
    require(not root.exists(), "destination already exists")
    files, report = build(
        *data, platform.python_implementation() + " " + platform.python_version()
    )
    root.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=root.parent) as tmp:
        stage = Path(tmp) / "audit_set"
        for name, blob in files.items():
            p = stage / name
            p.parent.mkdir(exist_ok=True, parents=True)
            p.write_bytes(blob)
        del files
        require(report == check(stage, *data), "inconsistent replay")
        require(not wide.ordinary(root).exists(), "destination already exists")
        stage.rename(root)
    return report


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    actions = cli.add_subparsers(dest="action", required=True)
    p = actions.add_parser("inspect", help="Count row shapes without printing values")
    p.add_argument("case")
    p.add_argument("path", help="JSON Pointer to an array")
    for action in ("run", "check"):
        p = actions.add_parser(action)
        p.add_argument("mode", choices=("long", "wide"))
        for arg in ("case", "bindings", "policy", "directory"):
            p.add_argument(arg)
        p.add_argument("--repairs")
    a = cli.parse_args(argv)
    try:
        blob = wide.read_file(a.case)
        if a.action == "inspect":
            info = layout(blob, a.path)
        else:
            info = (run if a.action == "run" else check)(
                Path(a.directory),
                a.mode,
                blob,
                wide.read_file(a.bindings),
                wide.read_file(a.policy),
                wide.read_file(a.repairs) if a.repairs else b"[]",
            )
        print(encoded(info, pretty=True).decode(), end="")
        return 0
    except (ValueError, OSError, RecursionError, OverflowError, TypeError, KeyError) as exc:
        print(
            "Stopped:",
            str(exc) if isinstance(exc, InputError) else type(exc).__name__,
            file=sys.stderr,
        )
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
