"""Synthetic power bulletin. Check storage repairs and six equal-length delivery faults."""

from copy import deepcopy
from decimal import Decimal
from pathlib import Path
import json
import sys
import tempfile

import delivery
import ledger
from measure import require
import transcript as t

A = Path(__file__).resolve().parents[1] / "assets"


def exact_float(value):
    """For this example only, every exported value is binary-exact (0, 1.5, 70 or 500)."""
    if value is None:
        return None
    v = float(value)
    require(
        Decimal.from_float(v) == Decimal(value),
        "example needs a lossless JSON decimal writer",
    )
    return v


def example(cells):
    result = []
    for r in cells:
        result.append(
            dict(
                id=r["source_id"],
                as_printed=r["raw"],
                area=r["key"]["zone"],
                outcome={"keep": "usable", "duplicate": "copy"}.get(
                    r["state"], r["state"]
                ),
                converted={"number": exact_float(r["value"]), "unit": r["unit"]},
                codes=r["issues"],
            )
        )
    quality = {"input_count": len(result)}
    for name, status in (
        ("usable", "usable"),
        ("conflicts", "conflict"),
        ("missing", "missing"),
    ):
        quality[name] = sum(r["outcome"] == status for r in result)
    return dict(measurements=result, quality=quality)


def experiment(cells, delivered, plan):
    def test(data):
        result = delivery.compare(cells, delivery.load(ledger.encoded(data)), plan)
        ids = [r["id"] for r in data["measurements"]]
        return dict(
            count=len(ids) == len(cells),
            ids=sorted(ids) == sorted(r["source_id"] for r in cells),
            fields_match=result["matches"],
            errors=result["errors"],
        )

    trials = {"original": test(delivered)}

    def change(i, **values):
        data = deepcopy(delivered)
        data["measurements"][i].update(values)
        return test(data)

    trials["same_size_repeated_id"] = change(1, id="A:01")
    trials["leaked_conflict"] = change(2, converted={"number": 12, "unit": "kW"})
    trials["wrong_scale"] = change(0, converted={"number": 0.5, "unit": "kW"})
    trials["wrong_unit"] = change(-1, converted={"number": 70, "unit": "MW"})
    trials["zero_to_null"] = change(4, converted={"number": None, "unit": "kW"})
    data = deepcopy(delivered)
    data["quality"]["conflicts"] = 1
    trials["groups_instead_of_records"] = test(data)
    require(trials["original"]["fields_match"], "unexpected failure in sample")
    require(
        all(not d["fields_match"] for name, d in trials.items() if name != "original"),
        "missed a delivery fault",
    )
    return trials


def run(directory):
    directory.mkdir()
    inputs = {"main": (".csv", (A / "notice.csv").read_bytes())}
    policy = (A / "notice.rules.json").read_bytes()
    edits = (A / "notice.repairs.json").read_bytes()
    plan = delivery.load((A / "notice.delivery.json").read_bytes())
    report = t.run(directory / "reference", "long", policy, inputs, edits)
    cells = delivery.load((directory / "reference" / "cells.json").read_bytes())
    result = directory / "example.json"
    result.write_bytes(ledger.encoded(example(cells), pretty=True))
    tests = experiment(cells, json.loads(result.read_bytes()), plan)
    return dict(
        example="Synthetic aggregate power data only", impact=report, checks=tests
    )


def demo():
    with tempfile.TemporaryDirectory() as tmp:
        return run(Path(tmp) / "example")


if __name__ == "__main__":
    if len(sys.argv) > 2:
        raise SystemExit("Provide at most one new directory.")
    print(
        ledger.encoded(
            run(Path(sys.argv[1])) if len(sys.argv) == 2 else demo(), pretty=True
        ).decode(),
        end="",
    )
