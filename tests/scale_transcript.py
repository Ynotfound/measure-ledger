"""Independent synthetic control. 400 stations, two paired readings and five controls per station."""

from collections import Counter
import csv
import importlib
import io
from pathlib import Path
import sys
import time

S = Path(__file__).resolve().parents[1] / "skills" / "measure-ledger"
sys.path.insert(0, str(S / "scripts"))
t = importlib.import_module("transcript")
d = importlib.import_module("delivery")
ledger = importlib.import_module("ledger")
rules = {
    "keys": ["station"],
    "metric": "m",
    "value": "v",
    "unit": "u",
    "source": "id",
    "metrics": {
        "distance": {
            "target": "m",
            "units": {"cm": "0.01"},
            "places": 2,
            "lower": "0",
            "upper": "2000",
            "range_action": "exclude",
            "missing": {"ND": "no_readout"},
        }
    },
}
fixes = [
    {
        "id": "marker",
        "field": "v",
        "table": "main",
        "where": {"origin": "annotated"},
        "basis": "Synthetic station copy, a dagger marks layout only",
        "expect": 800,
        "undo": {"note": "†"},
    }
]


def source():
    data = io.StringIO(newline="")
    writer = csv.writer(data, delimiter="\t")
    writer.writerow(["id", "station", "m", "v", "u", "origin"])
    expected = []
    for g in range(400):
        # A duplicate and a conflict each affect an unedited row in a different way.
        for j, (site, v, unit, annotated, status, value) in enumerate(
            (
                ("A", str(g + 1) + "†", "m", True, "keep", f"{g + 1}.00"),
                ("A", str((g + 1) * 100), "cm", False, "duplicate", None),
                ("B", str(g + 1), "m", False, "conflict", None),
                ("B", str((g + 1) * 100 + 1) + "†", "cm", True, "conflict", None),
                ("C", "0", "m", False, "keep", "0.00"),
                ("D", "ND", "m", False, "missing", None),
                ("E", "<1", "m", False, "review", None),
                ("F", "-0.1", "m", False, "exclude", None),
                ("G", "6†", "m", False, "review", None),
            )
        ):
            identity = f"{g:04}-{j}"
            station = f"{g:04}{site}"
            writer.writerow(
                [
                    identity,
                    station,
                    "distance",
                    v,
                    unit,
                    "annotated" if annotated else "other",
                ]
            )
            expected.append(
                dict(
                    id=identity, station=station, raw=v, unit="m", state=status, x=value
                )
            )
    return data.getvalue().encode("utf-16"), expected


def run():
    raw, expected = source()
    policy = ledger.encoded({"encoding": "utf-16", **rules})
    start = time.perf_counter()
    files, stats = t.assemble(
        "long", policy, {"main": (".tsv", raw)}, ledger.encoded(fixes)
    )
    seconds = time.perf_counter() - start
    cells = d.load(files["cells.json"])
    plan = {
        "rows": "",
        "id": "source_id",
        "ordered": True,
        "take": "all",
        "fields": {
            "/source_id": "/id",
            "/state": "/state",
            "/unit": "/unit",
            "/raw": "/raw",
            "/value": "/x",
            "/key/station": "/station",
        },
    }
    good = d.compare(cells, expected, plan)
    if not good["matches"]:
        raise ValueError(good)
    if stats["impacts"] != Counter(direct=800, indirect=800, unchanged=2000):
        raise ValueError(stats)
    for i in range(0, len(expected), 9):
        expected[i + 2]["x"] = "1.00"
        expected[i + 4]["x"] = None
        expected[i + 8]["state"] = "keep"
    faulty = d.compare(cells, expected, plan)
    if faulty["errors"] != {"field_mismatch": 1200}:
        raise ValueError(faulty)
    print(
        {
            "control_rows": len(expected),
            "mismatches": good["errors"],
            "injected": 1200,
            "detected": faulty["errors"],
            "seconds_to_assemble": round(seconds, 3),
            "impact": stats["impacts"],
        }
    )


if __name__ == "__main__":
    run()
