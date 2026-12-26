"""Offline experiment on synthetic tables. Compare three increasingly specific checks."""

from collections import Counter
from copy import deepcopy
import json
from pathlib import Path
import tempfile

import wide
from ledger import parse
from measure import InputError, require


def compare():
    a = Path(__file__).resolve().parents[1] / "assets"
    config = (a / "wide.plan.json").read_bytes()
    sources = wide.supplied(
        [f"bulletin={a / 'bulletin.csv'}", f"supplement={a / 'supplement.json'}"]
    )
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "checked"
        summary = wide.run(config, sources, root)
        wide.verify(root, config=config, sources=sources)
        journal = (root / "audit/ledger.jsonl").read_bytes().splitlines()
        entries = [parse(line) for line in journal]
        report = parse((root / "audit/report.json").read_bytes())
    rules, targets, sheets = wide.settings(config)
    tables = [wide.prepare(s, targets, *sources[s["id"]]) for s in sheets]
    # Independently count the named columns from the two printed example tables.
    expected = Counter(
        wide.pointer(key, i, name)
        for key, size, fields in (
            ("bulletin", 5, ["均值/MW", "峰值 kW", "利用率"]),
            ("supplement", 4, ["avg~k/W", "rate", "loss"]),
        )
        for i in range(size)
        for name in fields
    )

    def experiment(log):
        result = {
            "count_ok": len(log) == sum(expected.values()),
            "coordinates_ok": Counter(item["source"] for item in log) == expected,
        }
        try:
            wide.reverse(tables, rules, log, report)
        except InputError as e:
            return {**result, "source_ok": False, "reason": str(e)}
        return {**result, "source_ok": True}

    trials = {"unchanged": experiment(entries)}
    # One omission offset by another cell read twice, without changing row numbers.
    repeated = deepcopy(entries)
    repeated[-1] = dict(repeated[-2], row=len(entries))
    trials["lost_blank_repeated_neighbor"] = experiment(repeated)
    # Swap values only. The journal still mentions every coordinate exactly once.
    swapped = deepcopy(entries)
    a0, a1 = swapped[0]["raw"], swapped[1]["raw"]
    a0["reading"], a1["reading"] = a1["reading"], a0["reading"]
    trials["swapped_readings"] = experiment(swapped)
    # Two equal zeros conceal a mean/peak mix-up even with a raw value check.
    mixed = deepcopy(entries)
    by_ref = {e["source"]: e["raw"] for e in mixed}
    first = by_ref["/bulletin/2/均值~1MW"]
    second = by_ref["/bulletin/2/峰值 kW"]
    require(first["reading"] == second["reading"] == "0", "example changed")
    first["stat"], second["stat"] = second["stat"], first["stat"]
    trials["swapped_statistics_equal_zeros"] = experiment(mixed)
    require(all(trials["unchanged"].values()), "unexpected rejection of source")
    require(
        all(not t["source_ok"] for k, t in trials.items() if k != "unchanged"),
        "an injected fault escaped the source check",
    )
    return {
        "example": "synthetic aggregate tables",
        "summary": summary,
        "missing_events": sum(report["missing_reasons"].values()),
        "checks": trials,
    }


if __name__ == "__main__":
    print(json.dumps(compare(), indent=2))
