"""Metamorphic check on the bundled fictional devices. The row-level model is deliberately wrong."""

from copy import deepcopy
from pathlib import Path
import math

from ua_io import loads, snapshot, need, canonical
from ua_stats import analyze


def compare():
    assets = Path(__file__).resolve().parent.parent / "assets"
    plan = loads((assets / "calibration.json").read_text("utf8"))
    src = snapshot(assets / "readings.csv")
    result = analyze(src, plan)["outcomes"][0]
    primary = result["contrasts"][0]
    wrong = {
        **plan,
        "basis": "Deliberately false here. Each reading treated as independent.",
        "unit_key": "row",
        "replicates": "stop",
    }
    rows = analyze(src, wrong)["outcomes"][0]
    need(result["counts"] == rows["counts"], "Different cleaning")
    need(
        [(v["at"], v["value"], v["reason"]) for v in result["decisions"]]
        == [(v["at"], v["value"], v["reason"]) for v in rows["decisions"]],
        "Different observations",
    )
    used = {r["at"] for r in result["decisions"] if r["reason"] == "used"}
    augmented = deepcopy(src)
    for r in src["rows"]:
        if r["at"] in used:
            copy = deepcopy(r)
            copy["at"] += "-repeated"
            copy["cells"]["reading"] += "-repeated"
            augmented["rows"].append(copy)
    twice = deepcopy(plan)
    twice["source"]["expected_rows"] = len(augmented["rows"])
    # This experiment is in memory. Do not identify the transformed data with the source file.
    augmented["file"] = "synthetic_in_memory"
    from ua_io import sha

    augmented["sha256"] = sha(canonical(augmented["rows"]).encode())
    full = analyze(augmented, twice)["outcomes"][0]
    stable = full["contrasts"][0]
    need(full["counts"]["used"] == 2 * len(used), "Replication missing")
    need((primary["n_A"], primary["n_B"]) == (stable["n_A"], stable["n_B"]), "Unit counts changed")
    for k in ["estimate", "p", "df", "se"]:
        need(
            math.isclose(primary[k], stable[k], rel_tol=1e-11, abs_tol=1e-14),
            "Repeated readings changed " + k,
        )
    need(
        all(
            math.isclose(a, b, rel_tol=1e-11, abs_tol=1e-14)
            for a, b in zip(primary["ci"], stable["ci"], strict=True)
        ),
        "Repeated readings changed the interval",
    )

    def compact(r):
        return {k: r[k] for k in ("n_A", "n_B", "estimate", "se", "ci", "df", "p")}

    return dict(
        synthetic=True,
        unit="mV",
        statistic="Welch t with 95% CI, revised - reference",
        cleaned=len(used),
        invalid_reading_model=compact(rows["contrasts"][0]),
        device_model=compact(primary),
        repeated_readings=full["counts"]["used"],
        repeated_device_model=compact(stable),
    )


if __name__ == "__main__":
    print(canonical(compare()))
