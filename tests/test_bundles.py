"""Declared compound cells must survive conversion, deduplication and replay intact."""

from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
import importlib
import io
from pathlib import Path
import sys
import tempfile
import unittest

SKILL = Path(__file__).resolve().parents[1] / "skills" / "measure-ledger"
sys.path.insert(0, str(SKILL / "scripts"))
b = importlib.import_module("bundles")
example = importlib.import_module("demo_bundles")
pack = b.encoded
CSV = (SKILL / "assets/survey.csv").read_bytes()
PLAN = (SKILL / "assets/survey.plan.json").read_bytes()
CFG = b.parse(PLAN)
ROWS, LOC = b.ledger.read_rows(CSV, ".csv", CFG["table"])
ARGS = CSV, ".csv", PLAN
Error = b.InputError


def one(i, cfg=CFG, **update):
    return b.classify([{**ROWS[i - 1], **update}], None, cfg)[0][0]


def issues(item):
    return {x["code"] for x in item["issues"]}


class SurveyTests(unittest.TestCase):
    def test_every_row(self):
        cells, clean, groups, report = b.classify(ROWS, LOC, CFG)
        self.assertEqual([r["row"] for r in clean], [1, 7, 9, 14, 16, 21, 22])
        self.assertEqual([r["locator"] for r in cells], LOC)
        self.assertEqual([r["raw"] for r in cells], ROWS)
        self.assertEqual(
            [r["state"] for r in cells],
            (
                "keep missing missing conflict conflict duplicate keep review keep duplicate "
                "review review exclude keep review keep conflict conflict review missing keep keep"
            ).split(),
        )
        self.assertEqual(
            report["states"],
            dict(
                rows=22, keep=7, review=5, missing=3, exclude=1, conflict=4, duplicate=2
            ),
        )
        self.assertEqual([g["chosen"] for g in groups], [None, None, 7, 9, None])
        self.assertEqual(report["issues"]["percent"], {"share_disagreement": 1})
        self.assertEqual(report["changes"]["unit"]["map_unit"], 3)

    def test_complementary_copies_are_never_spliced(self):
        rows = ROWS[1:3]
        cells, clean, groups, rpt = b.classify(rows, None, CFG)
        self.assertEqual(clean, [])
        self.assertEqual(
            groups[0]["incomplete_coverage"],
            {"center": [1], "low": [1, 2], "high": [2]},
        )
        self.assertEqual(rpt["complementary_gaps"], 1)
        self.assertIsNone(cells[0]["parts"]["high"]["exact"])
        self.assertIsNone(cells[1]["parts"]["center"]["exact"])
        full = {**rows[0], "reading": "4 [2, 6]"}
        _, result, groups, _ = b.classify(rows + [full], None, CFG)
        self.assertEqual(groups[0]["candidates"], [3])
        self.assertEqual(result[0]["parts"]["low"]["exact"], "2")

    def test_equal_rounded_bounds_do_not_merge(self):
        cells, clean, groups, _ = b.classify(ROWS[3:5], None, CFG)
        self.assertFalse(clean)
        self.assertEqual([v["parts"]["high"]["value"] for v in cells], ["0.2", "0.2"])
        self.assertEqual(groups[0]["distinct"], 2)

    def test_count_and_percent_agree_but_denominators_differ(self):
        cells, clean, groups, _ = b.classify(ROWS[16:18], None, CFG)
        self.assertEqual(cells[0]["raw"]["reading"], cells[1]["raw"]["reading"])
        self.assertEqual(groups[0]["distinct"], 2)
        self.assertFalse(clean)

    def test_affine_temperature_spread_uses_scale_only(self):
        parts = one(9)["parts"]
        self.assertEqual(parts["center"]["exact"], "20")
        self.assertEqual(parts["spread"]["exact"], "5")
        self.assertEqual(parts["spread"]["conversion"]["offset"], "0")
        self.assertEqual(one(9, reading="32 ± 0")["state"], "keep")
        self.assertEqual(one(9, reading="185 ± 3")["state"], "review")
        self.assertEqual(one(9, reading="32 ± 180")["state"], "keep")
        self.assertEqual(one(9, reading="32 ± −9")["state"], "review")

    def test_mirror_axis_spread(self):
        cfg = deepcopy(CFG)
        cfg["table"]["metrics"]["temp"]["units"]["mirror"] = ["-1/2", "8"]
        leaf = one(9, cfg, reading="32 ± 10", unit="mirror")
        self.assertEqual(leaf["state"], "keep")
        self.assertEqual(b.signature(leaf), ("-8", "5"))

    def test_numeric_signs_and_spans(self):
        token = "  -1.0e-2  [ −0.023,\u00a0+3.40E-02 ]  "
        leaf = one(1, reading=token)
        self.assertEqual(b.signature(leaf), ("-1/100", "-23/1000", "17/500"))
        for k, expected in zip(
            ("center", "low", "high"), ("-1.0e-2", "−0.023", "+3.40E-02")
        ):
            p = leaf["parts"][k]
            aa, bb = p["span"]
            self.assertEqual(token[aa:bb], expected)
            self.assertEqual(p["token"], expected)
        self.assertEqual(b.signature(one(21)), ("-1/2", "-11/10", "0"))
        self.assertEqual(one(7)["parts"]["high"]["exact"], "13")

    def test_published_interval_need_not_include_estimate(self):
        cfg = deepcopy(CFG)
        cfg["layouts"]["shift"]["contains"] = False
        self.assertEqual(one(8, cfg)["state"], "keep")
        self.assertEqual(issues(one(8)), {"outside_interval"})
        self.assertIn("reversed_bounds", issues(one(8, cfg, reading="0 [2, 1]")))

    def test_unsupported_syntax_reviewed_intact(self):
        for value in (
            "2 [1,3]*",
            "2 [1,3)",
            "2 [1,2,3]",
            "2 [1–3]",
            "2 [1,3] [0,4]",
            "2.0 [1,3] kg",
            "≤1 [0,2]",
            "1 [≤0, 1]",
            "1 [0, \ufffd]",
            "5",
            "2 (1,3)",
        ):
            with self.subTest(value=value):
                cell = one(1, reading=value)
                self.assertEqual(cell["raw"]["reading"], value)
                self.assertEqual(cell["state"], "review")
        for value in ("2 ± 3 ± 4", "2 ± <1", "1 +/- 2", "10 ≈ 3", "2 ± 1*"):
            self.assertEqual(one(9, reading=value)["state"], "review")

    def test_en_dash_and_full_width(self):
        cfg = deepcopy(CFG)
        cfg["layouts"]["shift"].update(separator="–", brackets="（）")
        leaf = one(1, cfg, reading="−2 （−3–−1）")
        self.assertEqual(b.signature(leaf), ("-2", "-3", "-1"))
        self.assertEqual(one(14, reading="１ (６．２％)")["state"], "keep")

    def test_percent_rounding_ties(self):
        cfg = deepcopy(CFG)
        cfg["layouts"]["pass"]["rounding"] = "half_up"
        self.assertEqual(one(14)["state"], "keep")
        self.assertIn("share_disagreement", issues(one(15)))
        self.assertEqual(one(15, cfg)["state"], "keep")
        self.assertIn("share_disagreement", issues(one(14, cfg)))
        self.assertEqual(one(14, reading="1 (16.7%)", total="6")["state"], "keep")

    def test_percent_places_and_denominator_grammar(self):
        for v, d, code in (
            ("0 (0%)", "40", "percent_format"),
            ("1 (6.20%)", "16", "percent_format"),
            ("1 (0.62e1%)", "16", "percent_format"),
            ("1 (6.2)", "16", "layout_mismatch"),
            ("1 (6.2%)", "1.6e1", "denominator_format"),
            ("-1 (2.4%)", "42", "impossible_count"),
            ("2 (200.0%)", "1", "impossible_count"),
            ("1.5 (10.0%)", "15", "not_integer"),
            ("1 (5.0%)", "20.5", "not_integer"),
        ):
            with self.subTest(reading=v, total=d):
                leaf = one(14, reading=v, total=d)
                self.assertEqual(leaf["state"], "review")
                self.assertIn(code, issues(leaf))

    def test_scoped_missing(self):
        cfg = deepcopy(CFG)
        cfg["table"]["metrics"]["pass"]["missing"] = {"99": "masked"}
        cfg["layouts"]["pass"].update(
            percent_missing={"NR": "suppressed"}, denominator_missing={"?": "unknown"}
        )
        self.assertEqual(
            one(14, cfg, reading="99 (99.0%)", total="100")["state"], "missing"
        )
        self.assertEqual(one(14, cfg, reading="1 (NR)")["state"], "missing")
        self.assertEqual(one(14, cfg, total="?")["state"], "missing")
        self.assertEqual(one(14, cfg, reading="1 (1.0%)", total="99")["state"], "keep")
        self.assertEqual(one(14, cfg, reading="1 (NR%)", total="?")["state"], "missing")
        self.assertEqual(one(14, cfg, reading=None)["state"], "missing")
        self.assertEqual(one(9, reading="±")["state"], "missing")
        self.assertEqual(one(16)["state"], "keep")

    def test_unknown_and_flag_precedence(self):
        self.assertIn("unknown_metric", issues(one(9, measure="vague")))
        self.assertIn("blank_unit", issues(one(9, unit="")))
        self.assertEqual(one(9, reading="?", qc="bad")["state"], "exclude")
        self.assertEqual(one(1, qc="?", reading=None)["state"], "review")
        self.assertEqual(len(one(1, qc="check")["issues"]), 1)
        self.assertEqual(issues(one(1, unit="wrong")), {"unknown_unit"})

    def test_identity_and_provenance(self):
        self.assertEqual(one(1, station=None)["state"], "review")
        self.assertEqual(one(1, id="")["state"], "review")
        self.assertEqual(one(1, station="00\ufffd2")["state"], "review")
        rows = [ROWS[0], {**ROWS[0], "period": "w2"}, {**ROWS[0], "station": "1"}]
        self.assertEqual(len(b.classify(rows, None, CFG)[1]), 3)

    def test_synthetic_cli_demo(self):
        result = example.demo()
        self.assertEqual(result["first_available_rows"], [2, 2, 3])
        self.assertEqual(result["share_denominators"], ["10", "11"])
        self.assertIn("clean.json", result["same_ids_changed_endpoint"])


class StructuralTests(unittest.TestCase):
    def test_bad_layout_definitions(self):
        changes = [
            ("shift", {"separator": "."}),
            ("shift", {"separator": "-"}),
            ("shift", {"brackets": "(]"}),
            ("shift", {"contains": 1}),
            ("shift", {"basis": " "}),
            ("shift", {"kind": []}),
            ("temp", {"separator": "+"}),
            ("pass", {"places": True}),
            ("pass", {"rounding": "generic"}),
            ("pass", {"denominator": "station"}),
            ("rain", {"separator": ","}),
            ("drift", {"separator": "，"}),
        ]
        for name, update in changes:
            cfg = deepcopy(CFG)
            cfg["layouts"][name].update(update)
            with self.subTest(update=update), self.assertRaises(Error):
                b.validate(cfg)
        cfg = deepcopy(CFG)
        del cfg["layouts"]["rain"]
        with self.assertRaises(Error):
            b.validate(cfg)

    def test_unusable_unit_conventions(self):
        for name, update in [
            ("shift", {"units": {"cm": "-1"}}),
            ("temp", {"inline": True}),
            ("pass", {"integer": False}),
            ("pass", {"units": {"pairs": 2}}),
        ]:
            cfg = deepcopy(CFG)
            cfg["table"]["metrics"][name].update(update)
            with self.subTest(update=update), self.assertRaises(Error):
                b.validate(cfg)

    def test_extreme_factors_do_not_break_distances(self):
        cfg = deepcopy(CFG)
        cfg["table"]["metrics"]["temp"]["units"]["tiny"] = ["-1e-200", "1"]
        leaf = one(9, cfg, reading="1 ± 2", unit="tiny")
        self.assertEqual(leaf["state"], "keep")
        self.assertEqual(leaf["parts"]["spread"]["exact"], "1/" + "5" + "0" * 199)

    def test_structural_failure_before_output(self):
        for rows, loc in [
            ([], None),
            ([{}], None),
            (ROWS, ["same"] * len(ROWS)),
            ([{**ROWS[0], "unit": []}], None),
        ]:
            with self.assertRaises(Error):
                b.classify(rows, loc, CFG)
        for source, ext in [
            (b"x,x\n2,2\n", ".csv"),
            (b"\xff", ".csv"),
            (b'[{"a":1,"a":2}]', ".json"),
            (b"{}", ".txt"),
            (b'[{"a":false}]', ".json"),
        ]:
            with self.assertRaises(ValueError):
                b.assemble(source, ext, PLAN)

    def test_multiline_and_extra_column_location(self):
        data = CSV.replace(b"S001,", b'"Station\n001",', 1)
        files, _ = b.assemble(data, ".csv", PLAN)
        entries = [b.parse(v) for v in files["audit/cells.jsonl"].splitlines()]
        self.assertEqual(entries[0]["locator"], "L2-3")
        self.assertEqual(entries[1]["locator"], "L4")
        self.assertEqual(entries[13]["parts"]["denominator"]["column"], "total")

    def test_json_number_lexemes_and_original_bytes(self):
        src = pack(
            [{**ROWS[0], "station": "001", "total": None}, {**ROWS[-1], "reading": 2}]
        )
        src = src.replace(b'"reading":2', b'"reading":2.00e+0')
        files, _ = b.assemble(src, ".json", PLAN)
        row1, row2 = [b.parse(v) for v in files["audit/cells.jsonl"].splitlines()]
        self.assertEqual(row1["raw"]["station"], "001")
        self.assertEqual(row2["locator"], "/1")
        self.assertEqual(row2["parts"]["value"]["token"], "2.00e+0")
        self.assertEqual(files["inputs/source.json"], src)

    def test_json_span_after_non_bmp_and_padding(self):
        cfg = deepcopy(CFG)
        cfg["table"]["missing"]["🟡"] = "status in source"
        item = one(1, cfg, reading="🟡 [−1, 2]")
        self.assertEqual(item["state"], "missing")
        self.assertEqual(item["parts"]["low"]["span"], [3, 5])

    def test_independent_crosschecks(self):
        entries, clean, groups, rpt = b.classify(ROWS, LOC, CFG)
        check = b.crosscheck
        for target in ("mixed", "span", "group", "counts", "key", "representative"):
            e, c, g, r = deepcopy((entries, clean, groups, rpt))
            if target == "mixed":
                c[0]["parts"]["high"] = c[1]["parts"]["high"]
            elif target == "span":
                e[0]["parts"]["high"]["span"] = [0, 3]
            elif target == "group":
                g[0]["chosen"] = 2
            elif target == "counts":
                r["metrics"]["pass"]["missing"] += 1
            elif target == "key":
                c[0]["key"] = c[1]["key"]
            else:
                e[5]["same_as"] = 1
            with self.subTest(change=target), self.assertRaises(Error):
                check(ROWS, LOC, e, c, g, r)

    def test_replay_preserves_outputs_and_sources(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "audit"
            report = b.run(out, *ARGS)
            self.assertEqual(report, b.verify(out, *ARGS))
            with self.assertRaises(Error):
                b.run(out, *ARGS)
            with self.assertRaises(Error):
                b.verify(out, CSV, ".csv", PLAN + b"\n")
            for target in (
                "report.json",
                "manifest.json",
                "clean.json",
                "inputs/source.csv",
                "audit/cells.jsonl",
                "audit/groups.json",
                "audit/code/bundles.py",
            ):
                path = out / target
                raw = path.read_bytes()
                path.write_bytes(raw + b"\n")
                with self.subTest(path=target), self.assertRaises(Error):
                    b.verify(out, *ARGS)
                path.write_bytes(raw)
            (out / "extra").write_bytes(b"")
            with self.assertRaises(Error):
                b.verify(out, *ARGS)

    def test_app(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            redirect_stdout(io.StringIO()),
            redirect_stderr(io.StringIO()),
        ):
            files = [
                str(SKILL / "assets" / name)
                for name in ("survey.csv", "survey.plan.json")
            ]
            args = [*files, str(Path(tmp) / "ok")]
            self.assertEqual(b.main(["run"] + args), 0)
            self.assertEqual(b.main(["check"] + args), 0)
            self.assertEqual(b.main(["run"] + args), 2)
            self.assertEqual(b.main(["check", *files, str(Path(tmp) / "missing")]), 2)


if __name__ == "__main__":
    unittest.main()
