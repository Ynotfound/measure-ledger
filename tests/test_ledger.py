"""Run with python -B -m unittest discover -s tests -v from the repository root."""

from __future__ import annotations

import csv
import importlib
import json
from pathlib import Path
import random
import sys
import tempfile
import unittest
from fractions import Fraction

ROOT = Path(__file__).resolve().parents[1] / "skills" / "measure-ledger"
sys.path.insert(0, str(ROOT / "scripts"))
contract = importlib.import_module("contract")
ledger = importlib.import_module("ledger")
measure = importlib.import_module("measure")

FIXTURE = ROOT / "assets"
DATA = FIXTURE / "grid.csv"
RULES = FIXTURE / "grid.rules.json"


def row(value, unit="m", site="01", **kw):
    return {"k": site, "metric": "length", "value": value, "unit": unit, **kw}


def config(**settings):
    return {
        "keys": ["k"],
        "metric": "metric",
        "value": "value",
        "unit": "unit",
        "metrics": {"length": {"target": "m", "units": {"cm": "1/100", "km": 1000}, **settings}},
    }


def evaluate(value, unit="m", **spec):
    log, _ = measure.reconcile([row(value, unit)], config(**spec))
    return log[0]


class QuantityTests(unittest.TestCase):
    def test_zero_is_observed(self):
        self.assertEqual((evaluate("0")["state"], evaluate("−0")["value"]), ("keep", "0"))

    def test_sign_and_exact_scientific_notation(self):
        self.assertEqual(evaluate("−１．２５Ｅ＋２", "cm")["value"], "-1.25")
        self.assertEqual(evaluate("+.5e-2")["value"], "0.005")
        raw = "9." + "8" * 90
        self.assertEqual(evaluate(raw)["value"], raw)

    def test_fail_on_invalid_numbers(self):
        for value in [
            "NaN",
            "Infinity",
            "99c",
            "∞",
            "1 2",
            "1e999",
            "2..3",
            "- 1",
            "=1+1",
            "3/7",
            "2 ± 0.1",
            "(4)",
            ">7",
            "—",
        ]:
            with self.subTest(value=value):
                self.assertEqual(evaluate(value)["state"], "review")
                self.assertIsNone(evaluate(value)["value"])

    def test_explicit_grouping_and_decimal_comma(self):
        self.assertEqual(evaluate("1,234")["state"], "review")
        self.assertEqual(evaluate("1,234", decimal=",")["value"], "1.234")
        self.assertEqual(evaluate("1,234", group=",")["value"], "1234")
        self.assertEqual(evaluate("1 234,5", group=" ", decimal=",")["value"], "1234.5")
        self.assertEqual(evaluate("1.23,4", group=".", decimal=",")["state"], "review")
        self.assertEqual(evaluate("1.2,345", group=",")["state"], "review")

    def test_unit_requires_documented_conversion(self):
        self.assertEqual(evaluate("3", "M")["state"], "review")
        self.assertIsNone(evaluate("3", "")["value"])
        self.assertEqual(evaluate("3", "", units={"": "1"})["value"], "3")
        self.assertEqual(evaluate("3 km", "", inline=True)["value"], "3000")
        self.assertEqual(evaluate("3 km", "cm", inline=True)["state"], "review")
        self.assertEqual(evaluate("3 km", "cm", inline=True)["value"], None)
        self.assertEqual(evaluate("3 km", "")["state"], "review")
        self.assertEqual(
            evaluate("2.3 μm", "", inline=True, units={"μm": "1e-6"})["value"], "0.0000023"
        )
        self.assertEqual(
            evaluate("2.3 µm", "", inline=True, units={"μm": "1e-6"})["state"], "review"
        )

    def test_offset_and_exact_ratio(self):
        spec = dict(target="°C", units={"°F": ["5/9", "-160/9"]})
        for temp, expected in [("68", "20"), ("32", "0"), ("-40", "-40")]:
            self.assertEqual(evaluate(temp, "°F", **spec)["value"], expected)
        self.assertEqual(evaluate("31", "°F", **spec)["state"], "review")
        self.assertEqual(evaluate("31", "°F", places=2, **spec)["value"], "-0.56")
        self.assertEqual(evaluate("31", "°F", places=2, **spec)["exact"], "-5/9")

    def test_ties(self):
        for x, even, up in [
            ("2.565", "2.56", "2.57"),
            ("-1.225", "-1.22", "-1.23"),
            ("1.395", "1.40", "1.40"),
            ("-0.005", "0.00", "-0.01"),
        ]:
            self.assertEqual(evaluate(x, places=2)["value"], even)
            self.assertEqual(evaluate(x, places=2, rounding="half_up")["value"], up)

    def test_measurement_states(self):
        for value, reason in [
            (None, "blank"),
            ("  ", "blank"),
            ("ND", "undetected"),
            ("-99", "suppressed"),
        ]:
            rec = evaluate(value, missing={"ND": "undetected", "-99": "suppressed"})
            self.assertEqual(rec["state"], "missing")
            self.assertEqual(rec["issues"][0]["reason"], reason)
            self.assertIsNone(rec["value"])
        self.assertEqual(evaluate("<0.05")["issues"][0]["code"], "censored_value")
        self.assertEqual(evaluate("<LOD", missing={"<LOD": "below_limit"})["state"], "missing")
        self.assertEqual(evaluate("-99")["state"], "keep")

    def test_thresholds_before_rounding_after_conversion(self):
        self.assertEqual(evaluate("100", "cm", upper=1)["state"], "keep")
        self.assertEqual(evaluate("100.1", "cm", upper=1, places=1)["state"], "review")
        self.assertEqual(evaluate("-1", lower=0, range_action="exclude")["state"], "exclude")
        warn = evaluate("200", upper=100, range_action="warn")
        self.assertEqual((warn["state"], warn["issues"][0]["severity"]), ("keep", "warn"))
        self.assertEqual(evaluate("150", "cm", integer=True)["state"], "review")

    def test_reproducible_integer_ratio_inversion(self):
        rng = random.Random(140)
        for _ in range(200):
            n = rng.randint(-(10**14), 10**14)
            rec = evaluate(str(n), "cm")
            self.assertEqual(Fraction(rec["value"]) * 100, n)
            self.assertEqual(rec["raw"]["value"], str(n))

    def test_rule_validation(self):
        for spec in [
            dict(places=-1),
            dict(places=True),
            dict(places=1000000),
            dict(units={"m": "2"}),
            dict(upper=4, lower=5),
            dict(group="."),
            dict(units={"mm": 0}),
            dict(units={"mm": "1/0"}),
            dict(units={"mm": ["1", "0", "4"]}),
            dict(action="reject"),
            dict(range_action="truncate"),
            dict(flags={"P": "pass"}),
        ]:
            with self.assertRaises(ValueError):
                measure.validate(config(**spec))


class ReconciliationTests(unittest.TestCase):
    def test_different_metrics_and_ids_are_not_duplicates(self):
        cfg = config()
        cfg["metrics"]["area"] = {"target": "m²"}
        entries, groups = measure.reconcile(
            [row("1"), row("1", site="1"), row("1", "m²", metric="area")], cfg
        )
        self.assertEqual([i["state"] for i in entries], ["keep"] * 3)
        self.assertEqual(groups, [])

    def test_typed_key_and_aliases(self):
        cfg = config()
        cfg.update(
            aliases={"D": "length"},
            key_rules={
                "k": {"casefold": True, "collapse": True, "map": {"east": "e"}, "allowed": ["e"]}
            },
        )
        entries, groups = measure.reconcile(
            [
                row("1", site=" EAST "),
                row("100", "cm", site="e", metric="D"),
                row("1", site="other"),
                row("2", site=""),
            ],
            cfg,
        )
        self.assertEqual([i["state"] for i in entries], ["keep", "duplicate", "review", "review"])
        self.assertEqual(groups[0]["rows"], [1, 2])

    def test_conflicting_roundoff(self):
        entries, groups = measure.reconcile([row("1.401"), row("1.402")], config(places=1))
        self.assertEqual([v["value"] for v in entries], ["1.4", "1.4"])
        self.assertEqual([v["state"] for v in entries], ["conflict", "conflict"])
        self.assertEqual(ledger.project(entries), [])
        self.assertIsNone(groups[0]["chosen"])

    def test_invalid_copy_does_not_erase_real_value(self):
        entries, _ = measure.reconcile([row("1", "kg"), row("100", "cm"), row(None)], config())
        self.assertEqual([x["state"] for x in entries], ["review", "keep", "missing"])
        self.assertEqual(ledger.project(entries)[0]["row"], 2)

    def test_unknown_qc_and_known_exclusion(self):
        cfg = config()
        cfg.update(flag="f", flags={"P": "pass", "W": "warn", "X": "exclude"})
        rows = [row("1", f=v) for v in ["W", "P", "?", "X"]]
        log, groups = measure.reconcile(rows, cfg)
        self.assertEqual([v["state"] for v in log], ["duplicate", "keep", "review", "exclude"])
        self.assertEqual(groups[0]["chosen"], 2)

    def test_all_missing_is_visible(self):
        log, groups = measure.reconcile(
            [row(None), row("NA")], config(missing={"NA": "not_reported"})
        )
        report = ledger.summarize(log, groups)
        self.assertTrue(report["all_missing"])
        self.assertFalse(report["has_usable_values"])
        self.assertEqual(report["actions"]["missing"], 2)

    def test_bad_schema_is_rejected(self):
        for bad in [[], [{"value": 1}], [row(True)], [row(4.1)], [row({"weird": 1})]]:
            with self.assertRaises(ValueError):
                measure.reconcile(bad, config())

    def test_unrecognized_metric_keeps_evidence(self):
        rec = measure.reconcile([row("7", metric="?")], config())[0][0]
        self.assertEqual(rec["state"], "review")
        self.assertIsNone(rec["unit"])
        self.assertEqual(rec["raw"]["value"], "7")


class RoundTripTests(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.tmp = Path(d.name)
        self.out = self.tmp / "evidence"

    def test_fixture_has_exactly_one_decision_per_row(self):
        before = DATA.read_bytes()
        rep = ledger.run(DATA, RULES, self.out)
        self.assertEqual(rep, ledger.verify(self.out))
        self.assertEqual(before, DATA.read_bytes())
        self.assertEqual((self.out / "source.csv").read_bytes(), before)
        self.assertEqual(
            rep["actions"], dict(keep=6, missing=3, exclude=2, review=3, conflict=2, duplicate=2)
        )
        self.assertEqual(rep["review_rows"], [5, 6, 10, 11, 18])
        self.assertEqual(
            rep["missing_reasons"], {"not_detected": 1, "not_recorded": 1, "withheld": 1}
        )
        clean = json.loads((self.out / "clean.json").read_text("utf8"))
        self.assertEqual(
            [(r["row"], r["value"], r["unit"]) for r in clean],
            [
                (1, "500.0", "kW"),
                (4, "620.0", "kW"),
                (7, "0.0", "kW"),
                (12, "23.5", "%"),
                (13, "25", "%"),
                (17, "12000.0", "kW"),
            ],
        )

    def test_no_overwrite(self):
        self.out.mkdir()
        proof = self.out / "a"
        proof.write_text("keep", encoding="utf8")
        with self.assertRaises(ValueError):
            ledger.run(DATA, RULES, self.out)
        self.assertEqual(proof.read_text("utf8"), "keep")

    def test_reject_partial_and_corrupt_tables(self):
        source = self.tmp / "x.csv"
        for data in [
            b"",
            b"bad,header\n",
            b"a,a\n1,2\n",
            b"a,b\n1\n",
            b"c\n\xff",
            b"k,v\n1,\x00",
            b'a,b\n1,"bad\n',
        ]:
            source.write_bytes(data)
            with self.assertRaises((ValueError, csv.Error)):
                ledger.run(source, RULES, self.out)
            self.assertFalse(self.out.exists())

    def test_reject_nonstandard_json_and_duplicate_properties(self):
        for data in [b'{"x":1,"x":0}', b'{"x":[NaN]}', b'{"x":Infinity}']:
            with self.assertRaises(ValueError):
                ledger.parse(data)

    def test_replay_detects_corrupted_output_and_rule_changes(self):
        ledger.run(DATA, RULES, self.out)
        for relative in [
            "source.csv",
            "rules.json",
            "report.json",
            "ledger.jsonl",
            "groups.json",
            "clean.json",
            "code/measure.py",
        ]:
            p = self.out / relative
            before = p.read_bytes()
            p.write_bytes(before + b" ")
            with self.subTest(path=relative), self.assertRaises(ValueError):
                ledger.verify(self.out)
            p.write_bytes(before)
        self.assertTrue(ledger.verify(self.out)["has_usable_values"])

    def test_replay_detects_numeric_error_even_when_counts_match(self):
        ledger.run(DATA, RULES, self.out)
        p = self.out / "clean.json"
        data = json.loads(p.read_bytes())
        data[0]["value"] = "600.0"
        p.write_bytes(ledger.encoded(data, pretty=True))
        with self.assertRaisesRegex(ValueError, "replay mismatch"):
            ledger.verify(self.out)

    def test_unknown_encoding_fails(self):
        with self.assertRaises(ValueError):
            ledger.read_rows(b"ok", ".csv", {"encoding": "unknown"})
        with self.assertRaises(UnicodeError):
            ledger.read_rows(b"\xff\xfe", ".csv", {})

    def test_gb_and_utf16_with_newlines_in_a_quoted_cell(self):
        s = 'k;metric;value;unit;note\r\n001;length;140;cm;"样本\r\n说明"\r\n'
        for enc in ["gb18030", "utf-16", "utf-8-sig"]:
            raw, loc = ledger.read_rows(
                s.encode(enc), ".csv", {"encoding": enc, "delimiter": ";"}
            )
            self.assertEqual(loc, ["L2-3"])
            self.assertEqual(raw[0]["note"], "样本\r\n说明")
            self.assertEqual(raw[0]["k"], "001")

    def test_json_numeric_lexemes_keep_precision(self):
        data = b'[{"k":"001","metric":"length","unit":"m","value":1.123456789012345678900}]'
        result = ledger.artifacts(data, ".json", ledger.encoded(config()))
        self.assertEqual(result["source.json"], data)
        self.assertEqual(json.loads(result["clean.json"])[0]["value"], "1.1234567890123456789")
        self.assertEqual(
            json.loads(result["ledger.jsonl"])["raw"]["value"], "1.123456789012345678900"
        )

    def test_deterministic_results(self):
        second = self.tmp / "second"
        for folder in [self.out, second]:
            ledger.run(DATA, RULES, folder)
        for item in self.out.rglob("*"):
            if item.is_file():
                self.assertEqual(
                    item.read_bytes(), (second / item.relative_to(self.out)).read_bytes()
                )

    def test_field_counts_count_each_observation_once(self):
        entries, groups = measure.reconcile([row("20.155", "cm")], config(places=2))
        cnt = ledger.summarize(entries, groups)["fields"]["value"]
        self.assertEqual(cnt["changed_records"], 1)
        self.assertEqual(cnt["events"], {"convert": 1, "round": 1})


class ContractTests(unittest.TestCase):
    def test_different_required_field_forms(self):
        for schema in [
            ["x", "y"],
            {"required": ["x", "y"]},
            {"fields": {"x": "foo", "y": "bar"}},
            {"required_fields": [{"name": "x"}, {"name": "y"}]},
            {"x": "foo", "y": "bar"},
            {"properties": {"x": {}, "y": {}}},
        ]:
            case = {"case_id": "01", "output_contract": schema}
            self.assertEqual(contract.required_fields(schema), ["x", "y"])
            checked = contract.check(case, {"case_id": "01", "x": 0, "y": []})
            self.assertEqual(checked["empty_fields_to_inspect"], ["y"])
            for broken in [{"case_id": 1, "x": 0, "y": []}, {"case_id": "01", "x": 0}]:
                with self.assertRaises(ValueError):
                    contract.check(case, broken)

    def test_ambiguous_contract_requires_explicit_list(self):
        req = {"case_id": "c", "output_contract": "Value, summary and proof"}
        actual = {"case_id": "c", "value": 0, "summary": "OK", "proof": ["R1"]}
        with self.assertRaises(ValueError):
            contract.check(req, actual)
        self.assertTrue(
            contract.check(req, actual, ["value", "summary", "proof"])["case_id_matches"]
        )

    def test_explicit_keys_do_not_hide_missing_fields(self):
        req = {"case_id": "c", "output_contract": {"required": ["x", "y"]}}
        with self.assertRaises(ValueError):
            contract.check(req, {"case_id": "c", "x": 0}, ["x"])

    def test_compensating_errors_and_reordering(self):
        expect = [["T", 1, "p"], ["T", 2, "p"]]
        self.assertTrue(contract.coverage(expect, expect[::-1])["matches"])
        extra = contract.coverage(expect, [expect[1], expect[1]])
        self.assertFalse(extra["matches"])
        self.assertEqual(extra["absent"], [{"coordinate": expect[0], "count": 1}])
        self.assertEqual(extra["unexpected"], [{"coordinate": expect[1], "count": 1}])
        with self.assertRaises(ValueError):
            contract.coverage([], [])


if __name__ == "__main__":
    unittest.main()
