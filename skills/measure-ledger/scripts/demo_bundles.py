"""Small synthetic survey. Show three tempting shortcuts, then edit a copy."""

from pathlib import Path
from tempfile import TemporaryDirectory

import bundles as b


def demo():
    assets = Path(__file__).resolve().parents[1] / "assets"
    args = (
        (assets / "survey.csv").read_bytes(),
        ".csv",
        (assets / "survey.plan.json").read_bytes(),
    )
    with TemporaryDirectory() as tmp:
        folder = Path(tmp) / "example"
        report = b.run(folder, *args)
        cells = [
            b.parse(line)
            for line in (folder / "audit/cells.jsonl").read_bytes().splitlines()
        ]
        clean_file = folder / "clean.json"
        clean = b.parse(clean_file.read_bytes())
        # Look at the same parsed rows under less informative comparison policies.
        indices = [2, 3]
        roles = ("center", "low", "high")
        first = [
            next(i for i in indices if cells[i - 1]["parts"][r]["exact"] is not None)
            for r in roles
        ]
        limits = [cells[i - 1]["parts"]["high"] for i in (4, 5)]
        shares = [cells[i - 1] for i in (17, 18)]
        result = dict(
            states=report["states"],
            first_available_rows=first,
            complementary_gaps=report["complementary_gaps"],
            rounded_highs=[p["value"] for p in limits],
            exact_highs=[p["exact"] for p in limits],
            identical_printed_shares=len({p["raw"]["reading"] for p in shares}) == 1,
            share_denominators=[p["parts"]["denominator"]["value"] for p in shares],
            row9_celsius={k: v["value"] for k, v in cells[8]["parts"].items()},
        )
        # A transcription into another kept row preserves both IDs and row count.
        clean[0]["parts"]["high"] = clean[1]["parts"]["high"]
        clean_file.write_bytes(b.encoded(clean))
        try:
            b.verify(folder, *args)
        except b.InputError as exc:
            result["same_ids_changed_endpoint"] = str(exc)
        else:
            raise RuntimeError("altered endpoint escaped verification")
        return result


if __name__ == "__main__":
    print(b.encoded(demo(), pretty=True).decode().strip())
