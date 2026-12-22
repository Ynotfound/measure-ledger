"""A local control experiment ONLY on the supplied invented 19-row example."""
from collections import Counter, defaultdict
from pathlib import Path
import json
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "excerpt-check" / "scripts"))
from excerpts import EXAMPLE
from ex_audit import audit
from ex_io import Files, rows
from ex_rules import Rules
from ex_values import Invalid

# The fictional author knows which rows are copies and which were transcribed incorrectly.
EXPECTED = {"keep": "E01 E02 E03 E04 E05 E13 E14 E19", "copy": "E15 E16 E18",
            "review": "E06 E07 E08 E09 E10 E11 E12 E17"}


def control(rounded):
    """Use the same schema and conversion. Leave out the independent passages."""
    f = Files(EXAMPLE)
    rules = Rules(f.plan)
    result = {}
    groups = defaultdict(list)
    for src in rules.sources:
        for _, _, row in rows(src["file"], f.read(src["file"])):
            d, _, _, issues = rules.map_row(row)
            key = rules.key(d)
            result[d["id"]] = "review"
            if issues:
                continue
            metric = rules.metrics[d["metric"]]
            try:
                y, conv = metric.convert(d["value"], d["unit"], src["numbers"])
            except Invalid:
                continue
            if not y.inside(metric.lo, metric.hi):
                continue
            obj = conv["result"]
            values = obj["display" if rounded else "exact"]
            groups[key].append((d["id"], (obj["kind"], tuple(sorted(values.items())))))
    for members in groups.values():
        if len({reading for _, reading in members}) == 1:
            first = min(k for k, reading in members)
            for k, _ in members:
                result[k] = "keep" if first == k else "copy"
    return result


def experiment():
    expected = {k: label for label, ids in EXPECTED.items() for k in ids.split()}
    report = audit(EXAMPLE)
    checked = {r["mapped"]["id"]: r["status"] for r in report["ledger"]}
    result = {}
    for tag, by_id in [("display + locator", control(True)), ("exact + locator", control(False)),
                       ("exact + passage when supplied", checked)]:
        if not len(expected) == len(report["ledger"]) == len(by_id) or set(expected) != set(by_id):
            raise ValueError("example IDs changed")
        wrong = sorted(k for k, v in by_id.items() if v != expected[k])
        result[tag] = {"correct": len(expected)-len(wrong), "total": len(expected),
                       "different": wrong, **Counter(by_id.values())}
    return result


if __name__ == "__main__":
    print(json.dumps(experiment(), indent=2))
