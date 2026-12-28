"""Compare a nested case with the same published table in CSV. All records are synthetic."""

import argparse
import csv
import json
from pathlib import Path
import tempfile
import sourceview as sv
import transcript
from ledger import encoded, parse

ASSETS = Path(__file__).resolve().parent.parent / "assets"


def data():
    with (ASSETS / "notice.csv").open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    table = []
    for r in rows:
        table.append(
            {
                "id": r["cell"],
                "panel": {"area": r["zone"], "quarter": r["quarter"]},
                "metric": r["indicator"],
                "raw/value": r["reading"],
                "unit~print": r["uom"],
                "qc": r["flag"],
                "page": r["page"],
            }
        )
    case = {"document": {"appendix": [{"body": table}]}}
    plan = {
        "main": {
            "basis": "Synthetic appendix A, one source record per printed measurement.",
            "rows": "/document/appendix/0/body",
            "fields": {
                "cell": "/id",
                "zone": "/panel/area",
                "quarter": "/panel/quarter",
                "indicator": "/metric",
                "reading": "/raw~1value",
                "uom": "/unit~0print",
                "flag": "/qc",
                "page": "/page",
            },
        }
    }
    return (
        "long",
        encoded(case),
        encoded(plan),
        (ASSETS / "notice.rules.json").read_bytes(),
        (ASSETS / "notice.repairs.json").read_bytes(),
    )


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument(
        "--example",
        type=Path,
        help="Preserve this synthetic input, mapping and replay in a new directory",
    )
    dest = cli.parse_args().example
    args = data()
    with tempfile.TemporaryDirectory() as tmp:
        here = Path(tmp)
        if dest is not None:
            here = sv.wide.ordinary(dest)
            here.mkdir()
            (here / "publication.json").write_bytes(args[1])
            (here / "bindings.json").write_bytes(encoded(parse(args[2]), pretty=True))
            args = (args[0], args[1], (here / "bindings.json").read_bytes(), *args[3:])
        out = here / "view"
        report = sv.run(out, *args)
        direct, _ = transcript.assemble(
            "long", args[3], {"main": (".csv", (ASSETS / "notice.csv").read_bytes())}, args[4]
        )
        got = parse((out / "cells.json").read_bytes())
        expected = parse(direct["cells.json"])
        cols = (
            "cell",
            "source_id",
            "raw",
            "state",
            "value",
            "unit",
            "exact",
            "representative",
            "repairs",
            "issues",
            "impact",
        )
        if [[r[k] for k in cols] for r in got] != [[r[k] for k in cols] for r in expected]:
            raise ValueError("CSV and nested source decisions differ")
        audit = [parse(v) for v in (out / "observations.jsonl").read_bytes().splitlines()]
        print(
            json.dumps(
                dict(
                    records=report["measurements"],
                    fields=report["fields"],
                    states=report["states"],
                    paired_fields=len(cols) * len(got),
                    duplicate=audit[1]["pointer"],
                    kept=audit[1]["accountable_to"],
                ),
                ensure_ascii=False,
                indent=2,
            )
        )


if __name__ == "__main__":
    main()
