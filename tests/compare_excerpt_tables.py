"""Compare two decisions on the same synthetic extractions. Run from the repo root."""
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import shutil
import sys

ROOT = Path(__file__).resolve().parents[1] / "skills" / "excerpt-check"
sys.path.insert(0, str(ROOT / "scripts"))

from ex_audit import audit

# Fixed before running the sample. All rows in the public fixture are invented.
KEEP = "C02 C05 C06 C07 C08 C10 C11 C14 C15 C16 C18 C20 C22".split()
COPY = {"C03": "C02", "C26": "C22", "C27": "C18"}
HOLD = "C01 C04 C09 C12 C13 C17 C19 C21 C23 C24 C25 C28 C29".split()
EXPECTED = {**dict.fromkeys(KEEP, "keep"), **dict.fromkeys(COPY, "copy"), **dict.fromkeys(HOLD, "review")}


def assess(path):
    result = audit(path)
    rows = {row["mapped"]["id"]: row for row in result["ledger"]}
    assert set(rows) == EXPECTED.keys() and len(result["ledger"]) == len(EXPECTED)
    diff = []
    for key in sorted(rows):
        row = rows[key]
        target = COPY.get(key, key if key in KEEP else None)
        if row["status"] != EXPECTED[key] or row["representative"] != target:
            diff.append(key)
    print("Matched decision and representative", len(rows) - len(diff), "/", len(rows))
    print("Differences", diff)
    print("Held records that leaked into the statistical table",
          [k for k in HOLD if rows[k]["status"] == "keep"])
    return diff


def main():
    with TemporaryDirectory() as tmp:
        folder = Path(tmp) / "assets"
        shutil.copytree(ROOT / "assets", folder)
        plan = folder / "table-plan.json"
        obj = json.loads(plan.read_bytes())
        del obj["evidence"]
        original = folder / "without-evidence.json"
        original.write_text(json.dumps(obj), encoding="utf-8")
        print("Exact comparison using only the locator")
        assess(original)
        print("Same rules with independent table check")
        remaining = assess(plan)
        if remaining:
            raise SystemExit(1)


if __name__ == "__main__":
    main()
