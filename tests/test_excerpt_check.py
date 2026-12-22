"""Independent synthetic readings, reference checks and changed-output tests."""
from __future__ import annotations

import csv
from fractions import Fraction as Q
import io
import json
from pathlib import Path
import random
import shutil
import sys
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1] / "skills" / "excerpt-check"
sys.path.insert(0, str(ROOT / "scripts"))

from ex_audit import audit
from ex_io import Files, inspect, loads, rows, decode
from ex_page import render
from ex_rules import Rules
from ex_values import Invalid, parse, fixed, ratio
from excerpts import EXAMPLE, build, check, sheet, guarded


class Numbers(unittest.TestCase):
    def test_conventions(self):
        for x, system, exact in [
            ("1,234", "comma", "617/500"), ("1,234", "us", "1234"),
            ("1.234,50", "eu", "2469/2"), ("−12 345,67", "space_comma", "-1234567/100"),
            ("12 345.67", "space_point", "1234567/100"), ("０．５０", "point", "1/2"),
            ("−1.25 × 10⁻³", "point", "-1/800"), ("+1.25*10^3", "point", "1250"),
            (".050E+1", "point", "1/2"), ("0", "point", "0"),
        ]:
            with self.subTest(x=x, system=system):
                self.assertEqual(parse(x, system).values, (Q(exact),))

    def test_wrong_conventions(self):
        for x, system in [("1,234", "point"), ("2.10", "comma"), ("03,01", "us"),
                          ("1.23.456,78", "eu"), ("123,456,789", "comma"),
                          ("2,34.56", "us"), ("1,2,3", "us"), ("5", "unknown"),
                          ("4 0", "space_point"), ("1,23.00", "point")]:
            with self.assertRaises(Invalid, msg=x):
                parse(x, system)

    def test_limits(self):
        for x in ["", "nan", "∞", "1e250", "1e-101", "5"*101, "4"*401, "2e", "1e2e3",
                  "1e+2.33", "1/2", "1 2", "1.0 (SD)", "3±-1", "9–3", "1–2–3", "3±2±1"]:
            with self.assertRaises(Invalid, msg=x):
                parse(x, "point")

    def test_reading_types(self):
        for text, kind, numbers in [
            ("−3.5--2", "range", ("-7/2", "-2")),
            ("1e-3–2e-3", "range", ("1/1000", "1/500")),
            ("−5 to −3", "range", ("-5", "-3")),
            ("-3 至 4", "range", ("-3", "4")),
            ("[2; 3]", "range", ("2", "3")),
            ("3+/-0", "pm", ("3", "0")),
            ("1.21(4)e-2", "pm", ("121/10000", "1/2500")),
            ("2.501(12)", "pm", ("2501/1000", "3/250")),
            ("≥ 100", ">=", ("100",)), ("<8", "<", ("8",)),
            ("≤ 0.04", "<=", ("1/25",)), (">−3", ">", ("-3",)),
        ]:
            with self.subTest(text=text):
                item = parse(text, "point")
                self.assertEqual((item.kind, item.values), (kind, tuple(map(Q, numbers))))

    def test_decimal_comma_interval(self):
        self.assertEqual(parse("[0,5;1,2]", "comma").values, (Q(1, 2), Q(6, 5)))

    def test_affine(self):
        for f, c in [("32", "0"), ("−40", "-40"), ("68 ± 1.8", "20.0(10)"),
                     ("32–212", "0–100"), ("<32", "<0"), ("212(9)", "100±5")]:
            self.assertEqual(parse(f, "point").convert(Q(5, 9), Q(-160, 9)), parse(c, "point"))

    def test_bound_is_not_a_point(self):
        self.assertEqual(len({parse(x, "point") for x in
                              ("5", "<5", "≤5", "≥5", ">5", "5±0", "5–5")}), 7)

    def test_display(self):
        for number, expected in [("1.125", "1.12"), ("1.135", "1.14"), ("-1.135", "-1.14"),
                                 ("-0.0001", "0.00"), ("1/3", "0.33"), ("-12.439", "-12.44")]:
            self.assertEqual(fixed(Q(number), 2), expected)
        self.assertEqual(fixed(Q("55/2"), 0), "28")

    def test_inverse_round_trip(self):
        rng = random.Random(42)
        for _ in range(256):
            a, b, d = rng.randint(-4000, 4000), rng.randint(1, 100), rng.randint(0, 200)
            source = parse(f"{a}±{d}", "point")
            y = source.convert(Q(b, 11), Q(-27315, 100))
            self.assertEqual(y.values, (Q(a*b, 11)-Q(27315, 100), Q(d*b, 11)))
            self.assertEqual(y.convert(Q(11, b), Q(27315*11, b*100)), source)

    def test_config_ratios(self):
        for bad in ["2/0", "2/-3", 0.1, "", "5,3"]:
            with self.assertRaises(ValueError):
                ratio(bad)
        with self.assertRaises(Invalid):
            parse("7", "point").convert(Q(-1), Q(0))


class Readers(unittest.TestCase):
    def test_reading_physical_lines(self):
        table = 'id,note\r\nE,"first\r\nsecond"\r\nF,x\r\n'
        a = list(rows("x.csv", table))
        self.assertEqual(a[0], (1, [2, 3], {"id": "E", "note": "first\r\nsecond"}))
        self.assertEqual(a[1][1], [4, 4])
        self.assertEqual(list(rows("x.tsv", "a\tb\n1\t2"))[0][2], {"a": "1", "b": "2"})

    def test_jsonl_preserves_number(self):
        s = '\n{"id":"a","n":1.200e-3}\n\n{"id":"b","n":null}\n'
        r = list(rows("a.ndjson", s))
        self.assertEqual(r[0][2]["n"], "1.200e-3")
        self.assertIsNone(r[1][2]["n"])
        self.assertEqual(r[1][1], [4, 4])
        self.assertEqual(list(rows("a.json", '{"records":[{"n":32}]}'))[0][2]["n"], "32")

    def test_duplicate_json(self):
        with self.assertRaises(ValueError):
            loads('{"a":1,"a":2}')
        with self.assertRaises(ValueError):
            loads('{"a":NaN}')

    def test_unstable_tables_rejected(self):
        for n, raw in [
            ("a.csv", "id,id\n1,1"), ("x.csv", "a,b\n1\n"), ("a.csv", "id, id \n1,2"),
            ("bad.csv", "a,b\n\nx,y"), ("x.json", '[{"x":true}]'),
            ("x.json", '[{"x":{"raw":42}}]'), ("x.jsonl", '{"x":2,"x":4}'),
            ("x.json", '{"no":"rows"}'), ("x.txt", "x"),
        ]:
            with self.assertRaises(ValueError):
                list(rows(n, raw))

    def test_encoding(self):
        for enc in ("utf-8-sig", "gb18030", "utf-16"):
            self.assertEqual(decode("测量".encode(enc), enc), "测量")
        for raw in (b"\xff", b"\0", "\ufffd".encode()):
            with self.assertRaises(ValueError):
                decode(raw, "utf-8-sig")

    def test_profile(self):
        item = inspect(EXAMPLE.with_name("extract.csv"), "utf-8-sig")
        self.assertEqual(item["records"], 14)
        self.assertEqual(item["columns"]["id"], {"present": 14, "blank": 0})
        self.assertNotIn("E01", json.dumps(item))

    def test_path_boundary(self):
        f = Files(EXAMPLE)
        for x in ["..", "../page4.txt", "/page4.txt", "C:/a", "a:b", "./plan.json", "a\\b"]:
            with self.assertRaises(ValueError):
                f.read(x)


class AuditCases(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name) / "输入 #1"
        shutil.copytree(EXAMPLE.parent, self.folder)
        self.plan = self.folder / "plan.json"
        self.obj = loads(self.plan.read_text(encoding="utf8"))
        self.out = self.folder.parent / "结果"

    def write(self, file, data):
        if not isinstance(data, str):
            data = json.dumps(data, ensure_ascii=False)
        (self.folder / file).write_text(data, encoding="utf8", newline="\n")

    def edit(self, file, before, after):
        s = (self.folder / file).read_text(encoding="utf8")
        self.assertIn(before, s)
        self.write(file, s.replace(before, after, 1))

    def run_plan(self):
        self.write("plan.json", self.obj)
        return audit(self.plan)

    @staticmethod
    def by_id(d, i):
        return next(r for r in d["ledger"] if r["mapped"].get("id") == i)

    def test_bookkeeping(self):
        d = self.run_plan()
        a = d["report"]
        self.assertEqual((a["rows"], a["kept"], a["copies"], a["review"]), (19, 8, 3, 8))
        self.assertEqual((a["status"], a["groups"], a["source_backed"]), ("partial", 13, 6))
        self.assertEqual(a["measurement_types"], {"point": 2, "range": 1, "pm": 4, "<": 1})
        self.assertEqual(a["profiles"][0]["unmapped"], ["operator_note"])
        self.assertEqual(len(d["changes"]), len(d["ledger"]))
        self.assertEqual([r["id"] for r in d["measurements"]],
                         ["E01", "E02", "E03", "E04", "E05", "E13", "E14", "E19"])
        self.assertEqual({r["id"] for r in d["review"]},
                         {"E06", "E07", "E08", "E09", "E10", "E11", "E12", "E17"})

    def test_spans_are_real(self):
        d = self.run_plan()
        for item in d["anchors"].values():
            line = (self.folder / item["file"]).read_text(encoding="utf8").splitlines()[item["line"]-1]
            i, j = item["span"]
            self.assertEqual(item["text"], line)
            self.assertEqual(line[i:j], item["excerpt"])
        self.assertIn("S00007", d["report"]["unused_anchors"])

    def test_measurement_type(self):
        d = self.run_plan()
        self.assertEqual(self.by_id(d, "E17")["issues"], ["E03.kind_mismatch"])
        self.assertEqual(self.by_id(d, "E04")["conversion"]["result"]["exact"], {"bound": "5"})
        self.assertEqual(self.by_id(d, "E04")["status"], "keep")

    def test_lost_sign_from_copy(self):
        d = self.run_plan()
        self.assertEqual(self.by_id(d, "E06")["issues"], ["E03.value_mismatch"])
        self.assertEqual(self.by_id(d, "E19")["status"], "keep")
        self.assertEqual(self.by_id(d, "E19")["conversion"]["result"]["exact"], {"value": "-4"})

    def test_map_does_not_erase(self):
        d = self.run_plan()
        r = self.by_id(d, "E15")
        self.assertEqual(r["raw"]["state"], "in shade")
        self.assertEqual(r["mapped"]["mode"], "shade")
        self.assertEqual(r["columns"]["mode"], ["state"])
        self.assertEqual(r["mapped"]["panel"], "A")
        self.assertEqual(r["representative"], "E01")
        self.assertIn("A01", r["rules"])

    def test_unknown_unit_and_missing(self):
        d = self.run_plan()
        for i, issue in [("E10", "U01.unknown_unit"), ("E11", "F02.missing.value"),
                         ("E12", "U02.outside_limits")]:
            self.assertEqual(self.by_id(d, i)["issues"], [issue])
        self.assertIsNone(self.by_id(d, "E11")["conversion"])

    def test_same_number_different_experiment(self):
        d = self.run_plan()
        x = [self.by_id(d, i) for i in ("E01", "E02", "E13", "E14")]
        self.assertEqual(len({r["group"] for r in x}), 4)
        self.assertTrue(all(r["status"] == "keep" for r in x))
        self.assertEqual(self.by_id(d, "E07")["issues"], ["E02.context_mismatch"])

    def test_rounding_never_settles_conflict(self):
        d = self.run_plan()
        x, y = [self.by_id(d, i) for i in ("E08", "E09")]
        a, b = [r["conversion"]["result"] for r in (x, y)]
        self.assertEqual(a["display"], b["display"])
        self.assertNotEqual(a["exact"], b["exact"])
        self.assertTrue(all(r["issues"] == ["D02.disagreement"] for r in (x, y)))

    def test_source_drift(self):
        self.edit("page4.txt", "Panel A, shade", "Panel B, shade")
        d = self.run_plan()
        for i in ("E01", "E15"):
            self.assertEqual(self.by_id(d, i)["issues"], ["E01.drift"])
        self.assertEqual(d["report"]["kept"], 7)
        self.assertEqual(self.by_id(d, "E02")["status"], "keep")

    def test_source_value_edited(self):
        self.edit("page4.txt", "20.0 ± 1.0", "20.0 ± 1.1")
        d = self.run_plan()
        self.assertEqual(self.by_id(d, "E01")["issues"], ["E03.value_mismatch"])
        self.assertEqual(self.by_id(d, "E15")["status"], "review")

    def test_missing_text(self):
        self.edit("anchors.json", "page4.txt", "not-present.txt")
        d = self.run_plan()
        self.assertEqual(self.by_id(d, "E01")["issues"], ["E01.unavailable_text"])
        self.assertEqual(self.by_id(d, "E02")["source"]["status"], "matched")

    def test_malformed_source_value(self):
        self.edit("page4.txt", "−4.0 °C", "not recorded °C")
        d = self.run_plan()
        for i in ("E06", "E19"):
            self.assertEqual(self.by_id(d, i)["issues"],
                             ["E01.unreadable_value", "D02.disagreement"])

    def test_unverified_is_not_verified(self):
        self.obj["evidence"]["policy"] = "required"
        d = self.run_plan()
        self.assertEqual(d["report"]["kept"], 6)
        self.assertEqual(self.by_id(d, "E14")["issues"], ["E01.no_anchor"])

    def test_no_source_conflict(self):
        self.obj.pop("evidence")
        d = self.run_plan()
        for i in ("E06", "E19", "E04", "E17"):
            self.assertEqual(self.by_id(d, i)["issues"], ["D02.disagreement"])
        self.assertEqual(d["report"]["source_backed"], 0)
        self.assertEqual(d["report"]["status"], "partial")

    def test_no_source_incomplete_peer(self):
        self.edit("extract.csv", "460.041,W/m²", "N/A,W/m²")
        self.assertEqual(self.by_id(self.run_plan(), "E09")["issues"], ["D02.incomplete_peer"])

    def test_ambiguous_headers(self):
        self.edit("second.jsonl", '"units":"℃"', '"units":"℃","unit":"°F"')
        self.assertEqual(self.by_id(self.run_plan(), "E15")["issues"], ["F01.ambiguous.unit"])

    def test_duplicate_ids(self):
        self.edit("second.jsonl", "E15", "E02")
        r = [x for x in self.run_plan()["ledger"] if x["mapped"]["id"] == "E02"]
        self.assertEqual(len(r), 2)
        self.assertTrue(all("F03.duplicate_id" in x["issues"] for x in r))

    def test_missing_context_never_collapses(self):
        self.edit("extract.csv", "E13,Q,fig7,A,shade,1", "E13,Q,fig7,A,shade,")
        x = self.by_id(self.run_plan(), "E13")
        self.assertIsNone(x["group"])
        self.assertIn("F02.missing.run", x["issues"])

    def test_decisions_order_independent(self):
        def decisions(d):
            return {r["mapped"]["id"]: (r["group"], r["representative"], r["status"])
                    for r in d["ledger"]}
        first = decisions(self.run_plan())
        self.obj["sources"].reverse()
        self.assertEqual(first, decisions(self.run_plan()))

    def test_unknown_metric(self):
        self.edit("extract.csv", "flux,12", "unmapped,12")
        self.assertEqual(self.by_id(self.run_plan(), "E10")["issues"], ["A01.unknown_metric"])

    def test_empty_input(self):
        self.obj["sources"] = self.obj["sources"][1:]
        self.write("second.jsonl", "")
        a = self.run_plan()["report"]
        self.assertEqual(a["empty_tables"], ["second.jsonl"])
        self.assertEqual(a["status"], "no_result")

    def test_clean_small_file(self):
        self.obj["sources"] = self.obj["sources"][:1]
        self.write("extract.csv", "id,paper,place,panel,mode,run,metric,value,unit\n"
                   "A,P,T2.1,A,shade,1,temperature,68 ± 1.8,°F\n")
        self.write("anchors.json", loads((self.folder / "anchors.json").read_text(encoding="utf8"))[:1])
        d = self.run_plan()
        self.assertEqual(d["report"]["status"], "complete")
        self.assertEqual(d["measurements"][0]["reading"]["exact"], {"value": "20", "delta": "1"})

    def test_duplicate_anchor(self):
        a = loads((self.folder / "anchors.json").read_text(encoding="utf8"))
        self.write("anchors.json", [a[0], a[0]])
        with self.assertRaisesRegex(ValueError, "duplicate anchor"):
            self.run_plan()

    def test_unit_rules(self):
        table = self.obj["metrics"]["temperature"]["units"]
        for name, row in [("°C", {"factor": "2"}), ("K", {"factor": "-1"}),
                          ("K", {"factor": "1", "aliases": ["℃"]})]:
            old = table[name]
            table[name] = row
            with self.assertRaises(ValueError):
                Rules(self.obj)
            table[name] = old

    def test_alias_rejected(self):
        self.obj["aliases"]["panel"] = {"A": "B", "B": "C"}
        with self.assertRaises(ValueError):
            Rules(self.obj)
        self.obj["aliases"]["panel"] = {}
        self.obj["columns"]["id"].append("source")
        with self.assertRaises(ValueError):
            Rules(self.obj)

    def test_prefix_may_not_eat_an_inequality(self):
        self.edit("anchors.json", '"before": "Panel B, sun, run 1 | Flux "',
                  '"before": "Panel B, sun, run 1 | Flux < "')
        d = self.run_plan()
        self.assertEqual(self.by_id(d, "E17")["status"], "review")
        self.assertIn("E01.cut_boundary", self.by_id(d, "E17")["issues"])

    def test_prefix_may_not_eat_a_sign(self):
        self.edit("anchors.json", '"before": "Panel C, shade, run 1 | Surface temperature "',
                  '"before": "Panel C, shade, run 1 | Surface temperature −"')
        d = self.run_plan()
        self.assertIn("E01.cut_boundary", self.by_id(d, "E06")["issues"])

    def test_source_truncation(self):
        self.edit("anchors.json", '"after": " | mean ± SD"', '"after": ".0 °C | mean ± SD"')
        d = self.run_plan()
        self.assertEqual(self.by_id(d, "E01")["status"], "review")

    def test_output_regeneration(self):
        one = build(self.plan, self.out)
        self.assertEqual(check(self.plan, self.out), one)
        with self.assertRaises(ValueError):
            build(self.plan, self.out)
        for name in ("report.json", "measurements.csv", "groups.json", "anchors.json",
                     "ledger.jsonl", "review.json", "report.html", "changes.jsonl",
                     "measurements.json", "files.json"):
            path = self.out / name
            before = path.read_bytes()
            path.write_bytes(before + b" ")
            with self.assertRaisesRegex(ValueError, name):
                check(self.plan, self.out)
            path.write_bytes(before)
        (self.out / "extra.txt").write_text("extra")
        with self.assertRaisesRegex(ValueError, "Extra files: 1"):
            check(self.plan, self.out)

    def test_changed_hashes_alone_are_insufficient(self):
        import hashlib
        build(self.plan, self.out)
        path = self.out / "report.html"
        path.write_bytes(b"edited")
        f = self.out / "files.json"
        listing = loads(f.read_text(encoding="utf8"))
        listing["report.html"] = hashlib.sha256(b"edited").hexdigest()
        f.write_bytes((json.dumps(listing, sort_keys=True, indent=2) + "\n").encode())
        with self.assertRaisesRegex(ValueError, "report.html"):
            check(self.plan, self.out)

    def test_source_change_without_effect_on_values(self):
        build(self.plan, self.out)
        self.edit("page4.txt", "fictional", "synthetic")
        with self.assertRaisesRegex(ValueError, "report.json"):
            check(self.plan, self.out)

    def test_csv_preserves_kinds(self):
        d = self.run_plan()
        tab = {r["id"]: r for r in csv.DictReader(io.StringIO(sheet(d)))}
        self.assertEqual(tab["E04"]["bound_exact"], "q:5")
        self.assertEqual(tab["E04"]["value"], "")
        self.assertEqual(tab["E03"]["low_exact"], "q:420")
        self.assertEqual(tab["E03"]["high_exact"], "q:480")
        self.assertEqual(tab["E01"]["delta_exact"], "q:1")
        self.assertEqual(tab["E19"]["value"], "-4.00")
        self.assertEqual(tab["E14"]["evidence"], "locator_only")

    def test_escaped_content(self):
        self.edit("extract.csv", "E13,Q", "=1+1,Q")
        self.edit("extract.csv", "independent paper", "<b>test & data</b>")
        r = self.run_plan()
        html = render(r)
        self.assertIn("&lt;b&gt;test &amp; data&lt;/b&gt;", html)
        self.assertNotIn("<b>test & data</b>", html)
        self.assertIn("<mark>&lt; 5 W/m²</mark>", html)
        self.assertNotIn("<script", html)
        self.assertIn("'=1+1", sheet(r))
        self.assertEqual(self.by_id(r, "=1+1")["raw"]["id"], "=1+1")
        for v in (" @test", "\t", "＝1", " -1", "+ABC"):
            self.assertTrue(guarded(v).startswith("'"))

    def test_export_is_relocatable(self):
        build(EXAMPLE, self.out)
        self.assertEqual(check(self.plan, self.out)["kept"], 8)

    def test_no_partial_directory_after_error(self):
        self.edit("extract.csv", "operator_note", "mode")
        with self.assertRaises(ValueError):
            build(self.plan, self.out)
        self.assertFalse(self.out.exists())

    def test_prefix_may_not_eat_a_leading_digit(self):
        self.edit("anchors.json", '"before": "Panel A, shade, run 1 | Surface temperature "',
                  '"before": "Panel A, shade, run 1 | Surface temperature 2"')
        self.assertIn("E01.cut_boundary", self.by_id(self.run_plan(), "E01")["issues"])

    def test_cut_boundaries(self):
        from ex_source import clipped
        for bad in ["value +", "value ≤ ", "a 1e", "p 4.", "x <", "x <= ", "x ±", "x 2 to "]:
            self.assertTrue(clipped(bad, " | end"), bad)
        for bad in ["/m²", ".04", " ± 1 °C", "–22 °C", "⁻¹", " to 6", " · h"]:
            self.assertTrue(clipped("value ", bad), bad)
        self.assertFalse(clipped("value = ", " | mean ± SD"))
        self.assertFalse(clipped("结论：", "。"))

    def test_per_row_locales(self):
        self.obj.pop("evidence")
        self.obj["sources"] = [{"file": "mixed.csv", "number_column": "style",
                                "formats": {"DE": "comma", "US": "us"}}]
        self.write("mixed.csv", 'id,paper,place,panel,mode,run,metric,value,unit,style\n'
                   'm1,Q,f,A,sun,1,flux,"1,234",W/m²,DE\n'
                   'm2,Q,g,A,sun,1,flux,"1,234",W/m²,US\n'
                   'm3,Q,h,A,sun,1,flux,"1,234",W/m²,?\n')
        d = self.run_plan()
        x, y = d["measurements"]
        self.assertEqual(x["reading"]["exact"], {"value": "617/500"})
        self.assertEqual(y["reading"]["exact"], {"value": "1234"})
        self.assertEqual(d["review"][0]["issues"], ["N01.unknown_number_format"])
        self.assertEqual(self.by_id(d, "m3")["columns"]["@numbers"], ["style"])
        self.assertEqual(d["report"]["profiles"][0]["unmapped"], [])
        self.assertIn("未知格式", render(d))

    def test_conflicting_locale_hints(self):
        self.obj["sources"][0]["number_column"] = "style"
        with self.assertRaisesRegex(ValueError, "choose either"):
            self.run_plan()

    def test_separate_locale_column(self):
        self.obj["sources"] = [{"file": "extract.csv", "number_column": "unit",
                                "formats": {"DE": "comma"}}]
        with self.assertRaisesRegex(ValueError, "separate column"):
            self.run_plan()

    def test_case_sensitive_units(self):
        self.edit("extract.csv", "460.041,W/m²", "0.460041,MW/m²")
        self.assertIn("U01.unknown_unit", self.by_id(self.run_plan(), "E08")["issues"])

    def test_declared_comparison(self):
        from compare_excerpts import experiment
        a, b, c = experiment().values()
        self.assertEqual(a["different"], ["E04", "E07", "E08", "E09", "E19"])
        self.assertEqual(b["different"], ["E04", "E07", "E19"])
        self.assertEqual(c["different"], [])

    def test_randomized_spans(self):
        from ex_source import read_span
        from types import SimpleNamespace
        rng = random.Random(91965)
        t = Rules(self.obj).metrics["temperature"]
        for i in range(240):
            x = rng.randint(-510, 610)
            delta = rng.randint(1, 50)
            prefix = f"虚构样品 {i} | 台架值 = "
            suffix = " | mean ± SD"
            reading = f"{32+x*9} ± {delta*9} °F"
            anchor = {"line": 1, "file": "source.txt", "numbers": "point", "unit": "°F",
                      "before": prefix, "after": suffix}
            full = prefix + reading + suffix
            item = {}
            y = read_span(SimpleNamespace(line=lambda name, n, s=full: s), t, anchor, item)
            self.assertEqual(y.values, (Q(x*5), Q(delta*5)))
            self.assertEqual(item["excerpt"], reading)
            self.assertEqual(full[slice(*item["span"])], reading)

    def test_missing_id_or_quantity(self):
        self.edit("extract.csv", "E13,Q,fig7", ",Q,fig7")
        self.edit("extract.csv", "E12,Q,fig6,B,shade,2,emissivity", "E12,Q,fig6,B,shade,2,")
        d = self.run_plan()
        self.assertEqual(self.by_id(d, "E12")["issues"], ["F02.missing.metric"])
        self.assertIsNone(d["review"][-2]["id"])
        self.assertEqual(d["review"][-2]["issues"], ["F02.missing.id"])

    def test_corrupt_number(self):
        self.edit("extract.csv", "68 ± 1.8", "68???")
        d = self.run_plan()
        x = self.by_id(d, "E01")
        self.assertEqual(x["source"]["status"], "not_compared")
        self.assertEqual(x["issues"], ["N01.invalid_number"])
        self.assertEqual(self.by_id(d, "E15")["status"], "keep")

    def test_bad_source_fields(self):
        self.edit("page4.txt", "−4.0 °C", "−4.0 K")
        self.edit("page4.txt", "95 %", "102 %")
        self.edit("page4.txt", "20.0 ± 1.0 °C", "9"*4100 + " °C")
        d = self.run_plan()
        self.assertEqual(d["anchors"]["S00006"]["error"], "E01.unit_boundary")
        self.assertEqual(d["anchors"]["S00005"]["error"], "E01.source_outside_limits")
        self.assertEqual(d["anchors"]["S00001"]["error"], "E01.long_line")
        self.assertIn("E01.unit_boundary", render(d))

    def test_repeat_source_and_reuse_file(self):
        f = Files(self.plan)
        f.read("plan.json")
        with self.assertRaises(ValueError):
            f.read("plan.json", "utf-16")
        self.obj["sources"].append(self.obj["sources"][0])
        with self.assertRaisesRegex(ValueError, "listed twice"):
            self.run_plan()

    def test_cli_honest_exits(self):
        from contextlib import redirect_stderr, redirect_stdout
        from excerpts import main
        out, err = io.StringIO(), io.StringIO()
        plan, target = str(self.plan), str(self.out)
        with redirect_stdout(out), redirect_stderr(err):
            self.assertEqual(main(["inspect", str(self.folder / "extract.csv")]), 0)
            self.assertEqual(main(["run", plan, target]), 0)
            self.assertEqual(main(["verify", plan, target, "--strict"]), 3)
            self.assertEqual(main(["run", plan, target]), 2)
            self.assertEqual(main(["demo", str(self.folder / "demo")]), 0)
        self.assertIn('"status": "partial"', out.getvalue())
        self.assertIn("new output directory", err.getvalue())

    def test_undeclared_format(self):
        self.obj["sources"] = [{"file": "second.jsonl", "number_column": "unknown",
                                "formats": {"DE": "comma"}}]
        d = self.run_plan()
        self.assertEqual(d["report"]["kept"], 0)
        self.assertEqual(d["report"]["issues"]["N01.unknown_number_format"], 5)



    def test_same_passage_cannot_prove_two_experiments(self):
        a = loads((self.folder / "anchors.json").read_text(encoding="utf8"))
        a[1] = {**a[0], "place": a[1]["place"], "context": a[1]["context"]}
        self.write("anchors.json", a)
        d = self.run_plan()
        for i in ("E01", "E02", "E15"):
            self.assertEqual(self.by_id(d, i)["issues"], ["E02.shared_span"])
        self.assertEqual(self.by_id(d, "E03")["status"], "keep")

    def test_input_file_is_not_reference_text(self):
        self.edit("anchors.json", "page4.txt", "extract.csv")
        with self.assertRaisesRegex(ValueError, "separate text"):
            self.run_plan()



    def test_json_numeric_and_text_with_same_characters(self):
        self.obj.pop("evidence")
        self.obj["sources"] = [{"file": "raw.json", "numbers": "eu"}]
        common = {"id": "num", "paper": "X", "place": "t3", "panel": "sample",
                  "mode": "shade", "run": "1", "metric": "flux", "unit": "W/m²"}
        self.write("raw.json", [common | {"value": 1.234},
                                common | {"id": "txt", "run": "2", "value": "1.234"}])
        d = self.run_plan()
        num, txt = d["measurements"]
        self.assertEqual(num["reading"]["exact"], {"value": "617/500"})
        self.assertEqual(txt["reading"]["exact"], {"value": "1234"})
        self.assertEqual(self.by_id(d, "num")["numbers"], "json")
        self.assertEqual(self.by_id(d, "txt")["numbers"], "eu")


class Handoff(unittest.TestCase):
    def setUp(self):
        from handoff import reconcile
        self.report = audit(EXAMPLE)
        self.adapter = {
            "path": ["data", 0, "records"], "mode": "exact", "scope": "keep",
            "required": ["notes"],
            "columns": {"id": "i", "key.paper": "article", "kind": "type", "unit": "u",
                        "value": "v", "delta": "d", "bound": "b", "low": "lo", "high": "hi"},
        }
        self.rows = []
        for m in self.report["measurements"]:
            r = m["reading"]
            self.rows.append({"i": m["id"], "u": m["unit"], "article": m["identity"]["paper"],
                              "type": r["kind"], **{s: r["exact"].get(k)
                                                   for k, s in self.adapter["columns"].items()
                                                   if k in ("value", "delta", "bound", "low", "high")}})
        self.doc = {"case_id": "panel-study-demo", "data": [{"records": self.rows}], "notes": []}
        self.run_check = lambda: reconcile(self.report, self.doc, self.adapter)

    def test_reordered(self):
        self.rows.reverse()
        self.assertEqual(self.run_check(), 8)

    def test_wrong_quantity_or_unit(self):
        for k, bad in [("u", "K"), ("v", "21"), ("d", "0"), ("hi", "12"),
                       ("i", "E02"), ("article", "Q"), ("type", "point"), ("d", True)]:
            v = self.rows[0][k]
            self.rows[0][k] = bad
            with self.assertRaises(ValueError, msg=k):
                self.run_check()
            self.rows[0][k] = v

    def test_handoff_missing_field(self):
        self.doc.pop("notes")
        with self.assertRaisesRegex(ValueError, "top-level"):
            self.run_check()
        self.doc["notes"] = ""
        self.adapter["columns"].pop("delta")
        with self.assertRaisesRegex(ValueError, "components"):
            self.run_check()

    def test_handoff_no_lost_rows(self):
        self.rows.pop()
        with self.assertRaisesRegex(ValueError, "row count"):
            self.run_check()

    def test_handoff_wrong_case(self):
        self.doc["case_id"] = "other"
        with self.assertRaisesRegex(ValueError, "case_id"):
            self.run_check()

    def test_all_rows(self):
        self.adapter["scope"] = "all"
        self.adapter["columns"]["status"] = "state"
        for x in self.rows:
            x["state"] = "keep"
        for row in self.report["ledger"]:
            if row["status"] != "keep":
                self.rows.append({k: None for k in self.adapter["columns"].values()}
                                 | {"i": row["mapped"]["id"], "article": row["mapped"]["paper"],
                                    "state": row["status"]})
        self.assertEqual(self.run_check(), 19)
        self.rows[-1]["v"] = "0"
        with self.assertRaises(ValueError):
            self.run_check()

    def test_handoff_cli(self):
        from handoff import main
        from contextlib import redirect_stderr, redirect_stdout
        with TemporaryDirectory() as d, redirect_stderr(io.StringIO()), redirect_stdout(io.StringIO()):
            doc = Path(d) / "result.json"
            cfg = Path(d) / "spec.json"
            argv = list(map(str, [EXAMPLE, doc, cfg]))
            self.adapter["mode"] = "display"
            for x in self.rows:
                if x["v"] == "19/20":
                    x["v"] = 0.95
            self.rows[0]["v"] = 20
            cfg.write_text(json.dumps(self.adapter), encoding="utf8")
            doc.write_text(json.dumps(self.doc), encoding="utf8")
            self.assertEqual(main(argv), 0)
            self.adapter["path"] = ["data", -1]
            cfg.write_text(json.dumps(self.adapter), encoding="utf8")
            self.assertEqual(main(argv), 2)
