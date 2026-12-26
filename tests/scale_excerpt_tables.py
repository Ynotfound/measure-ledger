"""Self-contained scale check for an independent source table, with an integer oracle."""
import argparse
import csv
from fractions import Fraction
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import sys

ROOT = Path(__file__).resolve().parents[1] / "skills" / "excerpt-check"
sys.path.insert(0, str(ROOT / "scripts"))

from excerpts import build, check


def trial(n):
    with TemporaryDirectory() as scratch:
        work = Path(scratch)
        plan = {"version": 1, "case_id": "velocity-example", "identity": ["rep"],
                "metrics": {"velocity": {"target": "nm/s", "places": 2,
                                             "units": {"nm/s": {"factor": "1"},
                                                       "µm/s": {"factor": "1000"}}}},
                "sources": [{"file": "captures.csv", "numbers": "point"}],
                "evidence": {"file": "ref.json", "policy": "required"}}
        ref = {"version": 1, "tables": [{"file": "sheet.tsv", "paper": "Demo",
                "prefix": "Fig2/", "key_column": "Specimen", "context": {"rep": "Run"},
                "numbers": "comma",
                "measures": [{"column": "Speed (µm/s)", "metric": "velocity"}]}]}
        p = work / "plan.json"
        p.write_text(json.dumps(plan), encoding="utf8")
        (work / "ref.json").write_text(json.dumps(ref), encoding="utf8")
        expected = {}
        with (work / "sheet.tsv").open("w", encoding="utf8", newline="") as s, \
                (work / "captures.csv").open("w", encoding="utf8", newline="") as f:
            source, extracted = csv.writer(s, delimiter="\t"), csv.writer(f)
            source.writerow(["Specimen", "Run", "Speed (µm/s)"])
            extracted.writerow(["id", "paper", "place", "rep", "metric", "value", "unit"])
            for i in range(n):
                row, run = "R" + str(i // 3), 1 + i % 3
                units = 1000000 + 10 * ((i * 271) % 90000)
                source.writerow([row, run, f"{units // 1000000},{units % 1000000:06d}"])
                for name, offset in [("A", 0), ("B", 1), ("C", 0)]:
                    v = units + offset
                    key = name + str(i)
                    extracted.writerow([key, "Demo", "Fig2/" + row, run,
                                        "velocity", f"{v // 1000}.{v % 1000:03d}", "nm/s"])
                    if name == "A":
                        expected[key] = Fraction(units, 1000)
        result = work / "out"
        a = build(p, result)
        assert check(p, result) == a
        assert a["kept"] == a["copies"] == a["review"] == a["source_backed"] == n
        data = json.loads((result / "measurements.json").read_bytes())
        assert {r["id"]: Fraction(r["reading"]["exact"]["value"]) for r in data} == expected
        with (result / "measurements.csv").open(encoding="utf-8-sig", newline="") as f:
            table = list(csv.DictReader(f))
        assert len(table) == n
        assert {r["id"]: Fraction(r["value_exact"][2:]) for r in table} == expected
        for line in (result / "changes.jsonl").read_text("utf8").splitlines():
            row = json.loads(line)
            k = row["id"]
            status = dict(A="keep", B="review", C="copy")[k[0]]
            assert row["status"] == status
            assert row["representative"] == (None if status == "review" else "A" + k[1:])
            if status == "review":
                assert row["source"]["rounding_collision"] and row["issues"] == ["E03.value_mismatch"]
        print({k: a[k] for k in ["rows", "kept", "copies", "review", "source_backed"]})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("observations", type=int, nargs="?", default=2000)
    count = parser.parse_args().observations
    if not 1 <= count <= 16666:
        parser.error("use 1 to 16666 observations")
    trial(count)
