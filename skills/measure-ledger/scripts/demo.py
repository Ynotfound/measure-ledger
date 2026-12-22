"""One-command synthetic experiment. No network, model, paid tools or private data."""

from collections import Counter
from pathlib import Path
import json
import tempfile

from contract import coverage
from ledger import run, verify, parse, encoded
from measure import InputError, require


def compare():
    assets = Path(__file__).resolve().parents[1] / "assets"
    with tempfile.TemporaryDirectory() as tmp:
        result = Path(tmp) / "sample"
        report = run(assets / "grid.csv", assets / "grid.rules.json", result)
        rows = [parse(s) for s in (result / "ledger.jsonl").read_bytes().splitlines()]
        groups = parse((result / "groups.json").read_bytes())
        clean = parse((result / "clean.json").read_bytes())
        # Match on all original data fields except the unique source locator.
        raw = Counter(
            encoded({k: v for k, v in row["raw"].items() if k != "cell"}) for row in rows
        )
        # Ablation. Keep the keys, QC and conversions, change only when comparison happens.
        rounded = [g for g in groups if len({rows[n - 1]["value"] for n in g["rows"]}) == 1]
        hidden = [g["rows"] for g in rounded if g["chosen"] is None]
        coords = [r["raw"]["cell"] for r in rows]
        altered = coords[:]
        altered[1] = altered[0]
        diff = coverage(coords, altered)
        # A change of one numeric cell in an isolated copy leaves the counts unchanged.
        clean[0]["value"] = "501.0"
        (result / "clean.json").write_bytes(encoded(clean, pretty=True))
        caught = False
        try:
            verify(result)
        except InputError as exc:
            caught = "clean.json" in str(exc)
        require(caught, "edited measurement was not caught")
        return {
            "example": "synthetic two-quarter grid bulletin",
            "observations": report["observations"],
            "decisions": report["actions"],
            "equal_groups_raw_rows": sum(n > 1 for n in raw.values()),
            "equal_groups_rounded": len(rounded),
            "equal_groups_exact": report["duplicate_groups"],
            "conflicts_hidden_by_rounding": hidden,
            "changed_measurement_detected": caught,
            "coordinate_swap_with_repetition": diff,
        }


if __name__ == "__main__":
    print(json.dumps(compare(), indent=2, ensure_ascii=False))
