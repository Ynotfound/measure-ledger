"""Independent synthetic control from a rotating station roster. No real survey data."""

import csv
from collections import Counter
from decimal import Decimal, ROUND_HALF_EVEN
from fractions import Fraction
import importlib
import io
from pathlib import Path
import random
import sys

ROOT = Path(__file__).resolve().parents[1] / "skills/measure-ledger"
sys.path.insert(0, str(ROOT / "scripts"))
b = importlib.import_module("bundles")


def generate(n=256):
    rng = random.Random(31109)
    cells = []

    for j in range(n):

        def emit(suffix, metric, label, mark, state, *exact, total="", qc="ok"):
            cells.append(
                (
                    [
                        f"obs{len(cells) + 1:06}",
                        f"{j:04}{suffix}",
                        "d1",
                        metric,
                        label,
                        mark,
                        total,
                        qc,
                    ],
                    state,
                    tuple(str(Fraction(x)) for x in exact),
                )
            )

        k = rng.randrange(-10, 13)
        a = rng.randint(0, 45)
        r = rng.randrange(1, 7)
        z = rng.randint(3, 700)
        # A. Neither original is complete. Together their nonempty fields cover all roles.
        emit("a", "shift", f"{z} [{z - 2}, NA]", "mm", "missing")
        emit("a", "shift", f"NA [{z - 2}, {z + 3}]", "mm", "missing")
        # B. Two endpoints differ by less than one display increment.
        for suffix in ("01", "02"):
            emit("b", "shift", f"{z} [{z - 1}, {z + 2}.{suffix}]", "mm", "conflict")
        # C. Literal strings and units differ. Only one statement passed without a warning.
        emit("c", "shift", f"{z} [{z - 1}, {z + 1}]", "cm", "duplicate", qc="check")
        emit(
            "c",
            "shift",
            f"{z * 10} [{z * 10 - 10}, {z * 10 + 10}]",
            "mm",
            "keep",
            z * 10,
            z * 10 - 10,
            z * 10 + 10,
        )
        # D. A temperature difference of nine degrees F equals five degrees C.
        emit("d", "t", f"{32 + 9 * k} ± {9 * r}", "F", "keep", 5 * k, 5 * r)
        emit("d", "temp", f"{5 * k} ± {5 * r}", "C", "duplicate", qc="check")
        emit("d", "temp", f"{5 * k} ± {-r}", "C", "review")
        # E. A printed zero has the same appearance for different totals.
        for denominator in (z, z + 1):
            emit("e", "pass", "0 (0.0%)", "count", "conflict", total=denominator)
        # F. A separate Decimal calculation fixes the expected one-place string.
        count = 2 * a + 1
        percent = (Decimal(count) / 16).quantize(
            Decimal("0.1"), rounding=ROUND_HALF_EVEN
        )
        emit(
            "f",
            "pass",
            f"{count} ({percent}%)",
            "count",
            "keep",
            count,
            percent,
            1600,
            total=1600,
        )
        emit(
            "f",
            "pass",
            f"{count} ({percent + Decimal('0.1')}%)",
            "count",
            "review",
            total=1600,
        )
        emit("g", "pass", "NA", "count", "missing", total=z)
        emit("h", "pass", "1 (0.1%)", "count", "exclude", total=1600, qc="bad")
        emit(
            "i",
            "drift",
            f"−{z},5 (−{z + 1}; 0)",
            "mm",
            "keep",
            Fraction(-2 * z - 1, 2),
            -z - 1,
            0,
        )
        emit("j", "rain", f"{a}e-1", "cm", "keep", a)
        emit("k", "shift", f"{k} [{k + 1}, {k - 1}]", "mm", "review")
        emit("l", "temp", "24 ± 1?", "C", "review")
        emit("m", "rain", "", "mm", "missing")
    rng.shuffle(cells)
    buf = io.StringIO(newline="")
    writer = csv.writer(buf, delimiter="\t")
    writer.writerow("id station period measure reading unit total qc".split())
    writer.writerows(r for r, _, _ in cells)
    return buf.getvalue().encode("utf-16"), cells


def control(n=256):
    source, controls = generate(n)
    plan = b.parse((ROOT / "assets/survey.plan.json").read_bytes())
    plan["table"]["encoding"] = "utf-16"
    files, report = b.assemble(source, ".tsv", b.encoded(plan))
    logs = [b.parse(x) for x in files["audit/cells.jsonl"].splitlines()]
    clean = b.parse(files["clean.json"])
    assert len(logs) == len(controls) == n * 20
    expected = Counter(state for _, state, _ in controls)
    assert report["states"] == dict(rows=len(controls), **expected)
    assert report == b.parse(files["report.json"])
    assert files["inputs/source.tsv"] == source
    assert len(clean) == expected["keep"] == 5 * n
    expected_order = {
        "shift": ["center", "low", "high"],
        "t": ["center", "spread"],
        "pass": ["count", "percent", "denominator"],
        "drift": ["center", "low", "high"],
        "rain": ["value"],
    }
    accepted = {c["row"]: c for c in clean}
    complete, tempting, equal_at_display, equal_without_total = set(), {}, {}, {}
    for i, ((raw, state, exact), cell) in enumerate(zip(controls, logs), 1):
        assert raw[0] == cell["raw"]["id"] and cell["locator"] == f"L{i + 1}"
        assert cell["state"] == state, (raw, cell["state"])
        assert (i in accepted) == (state == "keep")
        if state == "keep":
            rec = accepted[i]
            assert rec["key"] == {"station": raw[1], "period": "d1"}
            assert rec["metric"] == ("temp" if raw[3] == "t" else raw[3])
            assert (
                tuple(rec["parts"][role]["exact"] for role in expected_order[raw[3]])
                == exact
            )
            complete.add(raw[1])
        if state == "duplicate":
            assert (
                controls[cell["same_as"] - 1][0][1] == raw[1]
                and cell["same_as"] in accepted
            )
        # Compare three common shortcuts on exactly the same parsed components.
        parts = cell["parts"]
        if raw[1].endswith("a"):
            tempting.setdefault(raw[1], set()).update(
                r for r, p in parts.items() if p["exact"] is not None
            )
        if raw[1].endswith("b"):
            equal_at_display.setdefault(raw[1], set()).add(
                tuple(parts[k]["value"] for k in expected_order["shift"])
            )
        if raw[1].endswith("e"):
            equal_without_total.setdefault(raw[1], set()).add(raw[4])
    names = [
        {key for key, roles in tempting.items() if len(roles) == 3},
        {key for key, seen in equal_at_display.items() if len(seen) == 1},
        {key for key, seen in equal_without_total.items() if len(seen) == 1},
    ]
    assert all(len(group) == n and not group.intersection(complete) for group in names)
    assert report["complementary_gaps"] == n
    assert report["contradictory_keys"] == 2 * n
    assert report["duplicate_keys"] == 2 * n
    return {
        "synthetic": True,
        "states": report["states"],
        "would_fill_across_rows": len(names[0]),
        "would_hide_endpoint_conflict": len(names[1]),
        "would_ignore_denominator_conflict": len(names[2]),
        "imported_from_these_keys": 0,
    }


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("run with assertions enabled")
    print(b.encoded(control(), pretty=True).decode().strip())
