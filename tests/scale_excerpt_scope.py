"""Check rule changes with known partitions, then inject equal-length export errors."""
from __future__ import annotations

from collections import Counter
import csv
import json
from pathlib import Path
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "skills" / "excerpt-check" / "assets"
sys.path.insert(0, str(ASSETS.parent / "scripts"))
from scope_check import compare, read_run, verify_export  # noqa: E402


def key(n):
    return "F" + str(n).zfill(5)


def generate(path, count):
    """Construct four balanced strata with algebraic ground truth."""
    old, new = {}, {}
    with (path / "ports.csv").open("w", newline="", encoding="utf8") as f:
        out = csv.writer(f)
        out.writerow("id paper place side cycle metric value unit".split())
        for i in range(count):
            base = 370 + i % 129
            # P2 is either identical to both readings, South only, North only or neither.
            gap = i % 4
            amounts = (base, base + int(gap != 0), base + [0, 1, 0, 2][gap])
            for j, side in enumerate(("North", "South", "P2")):
                idx = 3 * i + 1 + j
                w = amounts[j]
                value, unit = (f"{w // 1000}.{w % 1000:03d}", "kW/m²") if j == 1 else (w, "W/m²")
                out.writerow([key(idx), "simulated", f"Fig. {i + 1}", side, "01", "flux", value, unit])
                old[idx] = (("keep", "keep", "copy") if gap in (0, 2)
                            else ("review", "keep", "review"))[j]
                new[idx] = (("keep", "keep", "copy") if gap in (0, 1)
                            else ("keep", "review", "review"))[j]
    for name in ("ports-draft.json", "ports-current.json"):
        (path / name).write_bytes((ASSETS / name).read_bytes())
    return old, new


def run(groups=1024):
    if groups < 8 or groups > 16000 or groups % 4:
        raise ValueError("use a multiple of 4 from 8 through 16000")
    start = time.perf_counter()
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp)
        old, new = generate(path, groups)
        after = path / "ports-current.json"
        audit = compare(path / "ports-draft.json", after)
        assert audit["affected"] == 3 * groups
        assert audit["accepted_pairs"] == {"lost": groups // 2, "gained": groups // 2,
                                            "unchanged": 0}
        assert audit["identity_pairs"] == {"lost": groups, "gained": groups, "unchanged": 0}
        assert Counter(old.values()) == Counter(new.values())
        for x in audit["details"]:
            n = x["record"]
            assert (x["before"]["status"], x["after"]["status"]) == (old[n], new[n])
        expected = [i for i in new if new[i] == "keep"]
        assert [r["record"] for r in audit["expected_selection"]] == expected
        # A query is checked against the already evaluated rules, never the proposed rows.
        index = read_run(after)[-1]
        observed = path / "select.csv"

        def inspect(numbers):
            with observed.open("w", newline="", encoding="utf8") as f:
                out = csv.writer(f)
                out.writerow(("record", "file", "id"))
                out.writerows((n, "ports.csv", key(n)) for n in numbers)
            return verify_export(index, observed)

        exact = inspect(reversed(expected))
        assert exact["ok"] and exact["located"] == len(expected)
        stale = inspect(i for i in old if old[i] == "keep")
        assert not stale["ok"] and len(stale["missing"]) == len(stale["errors"]) == groups // 2
        changed = expected[:]
        count = len(changed) // 3
        changed[:count] = changed[count:2 * count]
        corrupt = inspect(changed)
        assert not corrupt["ok"] and len(corrupt["missing"]) == len(corrupt["errors"]) == count
        assert {x["record"] for x in corrupt["missing"]} == set(expected[:count])
        assert {x["record"] for x in corrupt["errors"]} == set(expected[count:2 * count])
        assert all(r["records"] == len(expected) for r in (exact, stale, corrupt))
        return dict(extractions=groups * 3, classifications_verified=groups * 6,
                    query_rows=len(expected), clean_errors=len(exact["errors"]),
                    stale_rows=len(stale["errors"]), missing=len(corrupt["missing"]),
                    duplicated=len(corrupt["errors"]), count_only_caught=0, bad_queries_caught=2,
                    seconds=round(time.perf_counter() - start, 3))


if __name__ == "__main__":
    print(json.dumps(run(), sort_keys=True))
