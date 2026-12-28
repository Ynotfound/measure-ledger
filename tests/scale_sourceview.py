"""Generate paired aggregate rows. Expected dispositions come from construction, not the solver."""

import importlib
import json
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
S = ROOT / "skills" / "measure-ledger"
if not S.is_dir():
    S = ROOT / "skill"
sys.path.insert(0, str(S / "scripts"))

demo_sourceview = importlib.import_module("demo_sourceview")
sourceview = importlib.import_module("sourceview")
parse = importlib.import_module("ledger").parse


def create(n):
    mode, _, mapping, rules, _ = demo_sourceview.data()
    rows, gold = [], []
    for i in range(n):
        text = str(1 + i % 800)
        v = str(100 + i)
        tests = [
            ("A", text + "e-3", "MW", "P", "keep", text + ".0"),
            ("A", text + ".00", "kW", "P", "duplicate", None),
            ("B", v + ".0000000000000000001", "kW", "P", "conflict", None),
            ("B", v + ".0000000000000000002", "kW", "P", "conflict", None),
            ("C", "-0", "kW", "P", "keep", "0.0"),
            ("D", "-999", "kW", "P", "missing", None),
            ("E", '"ND"', "MW", "P", "missing", None),
            ("F", "15000.000000000000001", "kW", "P", "review", None),
            ("G", "0.25", "kW", "P", "keep", "0.2"),
            ("H", "105", "kW", "X", "exclude", None),
            ("I", "null", "kW", "P", "missing", None),
            ("J", "2500e-3", "kW", "P", "keep", "2.5"),
        ]
        for name, literal, unit, flag, state, amount in tests:
            pos = len(rows)
            prefix = "/document/appendix/0/body/"
            row = dict(
                id=f"r{pos:05}",
                panel=dict(area=f"{i:04}{name}", quarter="2025-Q1"),
                metric="load",
                qc=flag,
                page="291",
            )
            row["unit~print"] = unit
            rows.append(json.dumps(row)[:-1] + ',"raw/value":' + literal + "}")
            owner = pos if state == "keep" else pos - 1 if state == "duplicate" else None
            raw = (
                literal
                if not literal.startswith('"') and literal != "null"
                else json.loads(literal)
            )
            gold.append(
                dict(
                    raw=raw,
                    state=state,
                    value=amount,
                    kind="null" if raw is None else "text" if name == "E" else "number",
                    pointer=f"{prefix}{pos}/raw~1value",
                    accountable_to=f"{prefix}{owner}/raw~1value" if owner is not None else None,
                )
            )
    case = ('{"document":{"appendix":[{"body":[' + ",".join(rows) + "]}]}}").encode("utf-8")
    return (mode, case, mapping, rules, b"[]"), gold


def run(n):
    data, gold = create(n)
    begin = time.perf_counter()
    files, result = sourceview.build(*data, "synthetic")
    actual = [parse(v) for v in files["observations.jsonl"].splitlines()]
    if len(actual) != len(gold):
        raise RuntimeError("record count mismatch")
    errors = [
        (i, k, g[k], r.get(k))
        for i, (r, g) in enumerate(zip(actual, gold))
        for k in g
        if k not in r or r[k] != g[k]
    ]
    if errors:
        raise RuntimeError((len(errors), errors[:6]))
    # Control: ordinary JSON float parsing erases the differences in these exact pairs.
    numeric = json.loads(data[1])["document"]["appendix"][0]["body"]
    merged = sum(
        numeric[i]["raw/value"] == numeric[i + 1]["raw/value"]
        for i in range(2, len(numeric), 12)
    )
    clipped = sum(numeric[i]["raw/value"] <= 15000 for i in range(7, len(numeric), 12))
    print(
        json.dumps(
            dict(
                rows=len(actual),
                field_checks=sum(map(len, gold)),
                errors=len(errors),
                states=result["states"],
                fields=result["fields"],
                ordinary_float_pairs_equal=merged,
                ordinary_float_excess_lost=clipped,
                seconds=round(time.perf_counter() - begin, 3),
            )
        )
    )


if __name__ == "__main__":
    run(int(sys.argv[1]) if len(sys.argv) > 1 else 300)
