"""Synthetic control totals and independent checks of source preservation."""

from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
import importlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest

S = Path(__file__).resolve().parents[1] / "skills" / "measure-ledger"
sys.path.insert(0, str(S / "scripts"))
t = importlib.import_module("transcript")
d = importlib.import_module("delivery")
demo = importlib.import_module("demo_transcript")
ledger = importlib.import_module("ledger")
Error = t.InputError
A = S / "assets"
P = (A / "notice.rules.json").read_bytes()
D = (A / "notice.repairs.json").read_bytes()
M = (A / "notice.delivery.json").read_bytes()
B = (A / "notice.csv").read_bytes()
ARGS = ("long", P, {"main": (".csv", B)}, D)
pack = ledger.encoded


class TranscriptTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.files, cls.report = t.assemble(*ARGS)
        cls.cells = d.load(cls.files["cells.json"])

    def test_control_by_physical_id(self):
        gold = [
            ("A:01", "keep", "500.0", "direct"),
            ("B:02", "duplicate", None, "indirect"),
            ("A:03", "conflict", None, "indirect"),
            ("B:04", "conflict", None, "direct"),
            ("A:05", "keep", "0.0", "unchanged"),
            ("A:06", "review", None, "direct"),
            ("A:07", "missing", None, "direct"),
            ("A:08", "review", None, "unchanged"),
            ("A:09", "keep", "1.5", "direct"),
            ("A:10", "exclude", None, "unchanged"),
            ("A:11", "missing", None, "unchanged"),
            ("A:12", "keep", "70.0", "direct"),
        ]
        self.assertEqual(
            [(r["source_id"], r["state"], r["value"], r["impact"]) for r in self.cells],
            gold,
        )
        self.assertEqual(self.cells[1]["representative"], "/main/0/reading")
        self.assertEqual(self.cells[1]["prior"]["value"], "500.0")
        self.assertEqual(self.cells[2]["prior"]["value"], "12.0")
        self.assertEqual(self.cells[5]["issues"], ["censored_value"])
        self.assertEqual(self.cells[6]["missing"], ["not_recorded"])
        self.assertEqual(self.cells[7]["input"], "4†")
        self.assertEqual(self.cells[9]["issues"], ["qc_exclude"])
        self.assertEqual(self.report["physical_repairs"], 6)
        self.assertEqual(self.report["decision_changes"], 8)
        self.assertEqual(self.files["inputs/001.csv"], B)
        self.assertEqual(self.files["repairs.json"], D)

    def test_reverse_from_independent_source(self):
        import csv

        rows = list(csv.DictReader(io.StringIO(B.decode("utf8"))))
        events = {e["cell"]: e for e in d.load(self.files["changes.json"])}
        for i, original in enumerate(rows):
            cell = self.cells[i]
            ref = f"/main/{i}/reading"
            self.assertEqual(cell["cell"], ref)
            self.assertEqual(cell["location"], "L" + str(i + 2))
            self.assertEqual(original["reading"], cell["raw"])
            if ref in events:
                self.assertEqual(events[ref]["before"], original["reading"])
                self.assertEqual(events[ref]["after"], cell["input"])
            else:
                self.assertEqual(cell["raw"], cell["input"])

    def test_no_edits_recovers_original(self):
        files, rep = t.assemble(*ARGS[:3], b"[]")
        self.assertEqual(rep["impacts"], {"unchanged": 12})
        self.assertEqual(rep["after"], self.report["before"])
        raw = ledger.artifacts(B, ".csv", P)
        self.assertEqual(files["audit/report.json"], raw["report.json"])
        self.assertEqual(files["audit/groups.json"], raw["groups.json"])

    def test_direct_is_not_decision(self):
        fixes = json.loads(D)
        original = deepcopy(fixes)
        data = B.replace(b"4\xe2\x80\xa0,", b"bad\xe2\x80\xa0,")
        fixes.append({**fixes[0], "where": {"cell": "A:08"}, "id": "bad", "expect": 1})
        files, report = t.assemble("long", P, {"main": (".csv", data)}, pack(fixes))
        r = d.load(files["cells.json"])[7]
        self.assertEqual(
            (r["state"], r["impact"], r["decision_changed"]),
            ("review", "direct", False),
        )
        self.assertEqual(original, json.loads(D))
        self.assertEqual(report["decision_changes"], 8)

    def test_literal_ids_and_lines(self):
        data = B.replace(b"A:01", b'" A:01 "').replace(b"unknown", b'"two\nlines"')
        b, _ = t.assemble("long", P, {"main": (".csv", data)}, D)
        cells = d.load(b["cells.json"])
        self.assertEqual(cells[0]["source_id"], " A:01 ")
        self.assertEqual(cells[7]["location"], "L9-10")
        self.assertEqual(cells[8]["location"], "L11")
        self.assertEqual(cells[0]["raw_unit"], "MW")

    def test_repair_rejects_invention(self):
        for value, recipe in [
            ("", {"note": "*"}),
            (None, {"utf8_as": "latin-1"}),
            ("�0", {"note": "0"}),
            ("1", {"utf8_as": "cp1252"}),
            ("1†", {"utf8_as": "cp1252"}),
            ("—", {"utf8_as": "big5"}),
            ("1.0", {"set": "56"}),
            ("2", {"note": "2"}),
            ("†", {"note": "†"}),
            ("3†", {"note": "*"}),
            ("2†", {"note": "†", "other": "?"}),
            ("A&amp;B", {"entity": "&amp;"}),
            ("&lt;&lt;", {"entity": "&lt;"}),
            ("1.25%", {"note": "%"}),
            ("1", {"entity": ""}),
        ]:
            with self.subTest(value=value, op=recipe), self.assertRaises(Error):
                t.repair(value, recipe)
        with self.assertRaises(Error):
            t.repair("mW*", {"note": "*"}, measurement=False)
        self.assertEqual(t.repair("−12[14]", {"note": "[14]"}), "−12")
        self.assertEqual(t.repair("Âµm", {"utf8_as": "latin-1"}), "µm")
        self.assertEqual(t.repair("&micro;m", {"entity": "&micro;"}), "µm")

    def test_no_broad_or_overlapping_writes(self):
        spec = json.loads(D)[0]
        for patch in [
            dict(where={}),
            dict(where={"page": "other"}),
            dict(where={"page": 1.0}),
            dict(where={"page?": "print"}),
            dict(expect=0),
            dict(expect=True),
            dict(expect=3),
            dict(field="cell"),
            dict(field="flag"),
            dict(field="zone"),
            dict(field="page"),
            dict(table="other"),
            dict(basis=" "),
            dict(extra=1),
        ]:
            with self.subTest(patch=patch), self.assertRaises(Error):
                t.assemble(*ARGS[:3], pack([{**spec, **patch}]))
        for other in [
            spec,
            {**spec, "id": "repeat"},
            {**spec, "id": "chain", "where": {"reading": "0.50"}, "expect": 1},
        ]:
            with self.assertRaises(Error):
                t.assemble(*ARGS[:3], pack([spec, other]))

    def test_scope_and_immutability(self):
        rules, tables = t.originals(*ARGS[:3])
        original = deepcopy(tables)
        t.apply(tables, json.loads(D))
        self.assertEqual(original, tables)
        with self.assertRaises(Error):
            t.originals("long", P, {"sheet": (".csv", B)})
        with self.assertRaises(Error):
            t.originals("stacked", P, ARGS[2])
        with self.assertRaises(Error):
            t.apply(tables, {"id": "x"})

    def test_wide_control(self):
        plan = (A / "wide.plan.json").read_bytes()
        inputs = {
            "bulletin": (".csv", (A / "bulletin.csv").read_bytes()),
            "supplement": (".json", (A / "supplement.json").read_bytes()),
        }
        b, s = t.assemble("wide", plan, inputs, b"[]")
        w, reference = t.wide.assemble(plan, inputs)
        self.assertEqual(s["impacts"], {"unchanged": 27})
        self.assertEqual(s["after"], reference["actions"])
        self.assertEqual(b["columns.json"], w["columns.json"])
        self.assertEqual(b["audit/clean.json"], w["audit/clean.json"])
        self.assertEqual(len(d.load(b["cells.json"])), 27)
        with self.assertRaises(Error):
            t.assemble("wide", plan, {"x": (".csv", B)}, b"[]")

    def test_two_measurements_share_one_unit(self):
        rules = {
            "keys": ["id"],
            "source": "p",
            "value": "v",
            "metric": "m",
            "unit": "u",
            "metrics": {"a": {"target": "µm"}, "b": {"target": "µm"}},
        }
        sheet = {
            "id": "width",
            "bind": {"id": {"column": "id"}, "u": {"column": "unit"}},
            "measures": [
                {
                    "column": c,
                    "basis": "constructed width",
                    "bind": {"m": {"literal": n}},
                }
                for c, n in [("a/1", "a"), ("~b", "b")]
            ],
        }
        data = {
            "width": (
                ".json",
                pack([{"id": "010", "unit": "Âµm", "~b": None, "a/1": "0"}]),
            )
        }
        fix = [
            dict(
                table="width",
                field="unit",
                where={"id": "010"},
                expect=1,
                id="legacy",
                basis="Synthetic prefix",
                undo={"utf8_as": "cp1252"},
            )
        ]
        b, s = t.assemble(
            "wide", pack(dict(rules=rules, sheets=[sheet])), data, pack(fix)
        )
        self.assertEqual(s["physical_repairs"], 1)
        self.assertEqual(s["impacts"], {"direct": 2})
        self.assertEqual(
            [r["cell"] for r in d.load(b["cells.json"])],
            ["/width/0/a~11", "/width/0/~0b"],
        )
        self.assertEqual(
            [r["state"] for r in d.load(b["cells.json"])], ["keep", "missing"]
        )
        self.assertEqual(
            [r["raw_unit"] for r in d.load(b["cells.json"])], ["Âµm", "Âµm"]
        )
        sheet["bind"]["id"] = {"column": "unit"}
        sheet["ignore"] = {"id": "placeholder"}
        with self.assertRaises(Error):
            t.assemble("wide", pack(dict(rules=rules, sheets=[sheet])), data, pack(fix))


class DeliveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = d.load(t.assemble(*ARGS)[0]["cells.json"])
        cls.data = d.load(pack(demo.example(cls.rows)))
        cls.plan = d.load(M)

    def test_individual_mutations(self):
        experiment = demo.demo()["checks"]
        self.assertEqual(len(experiment), 7)
        self.assertEqual(sum(v["count"] for v in experiment.values()), 7)
        self.assertEqual(sum(v["ids"] for v in experiment.values()), 6)
        self.assertEqual(
            [n for n, v in experiment.items() if v["fields_match"]], ["original"]
        )
        self.assertEqual(
            experiment["groups_instead_of_records"]["errors"], {"report_count": 1}
        )

    def test_truth_values_are_not_numbers(self):
        for value in [False, None, "0", {}, []]:
            other = deepcopy(self.data)
            other["measurements"][4]["converted"]["number"] = value
            self.assertEqual(
                d.compare(self.rows, other, self.plan)["errors"], {"numeric_value": 1}
            )
        self.assertFalse(d.same([False], [0]))
        self.assertFalse(d.same({"v": [1]}, {"v": [True]}))

    def test_decimals_and_null(self):
        from decimal import Decimal

        values = deepcopy(self.rows)
        data = deepcopy(self.data)
        values[0]["value"] = "1.00000000000000000001"
        data["measurements"][0]["converted"]["number"] = Decimal("1")
        self.assertFalse(d.compare(values, data, self.plan)["matches"])
        data["measurements"][0]["converted"]["number"] = Decimal(values[0]["value"])
        self.assertTrue(d.compare(values, data, self.plan)["matches"])
        del data["measurements"][1]["converted"]["number"]
        self.assertEqual(
            d.compare(values, data, self.plan)["errors"], {"missing_field": 1}
        )

    def test_empty_kept_table(self):
        plan = dict(
            rows="",
            id="cell",
            take="kept",
            fields={"/cell": "/ref", "/unit": "/u", "/value": "/x"},
        )
        rows = [r for r in self.rows if r["state"] != "keep"]
        self.assertTrue(d.compare(rows, [], plan)["matches"])
        self.assertFalse(d.compare(rows, [{}], plan)["matches"])
        kept = [
            dict(ref=r["cell"], u=r["unit"], x=r["value"])
            for r in self.rows
            if r["state"] == "keep"
        ]
        self.assertTrue(d.compare(self.rows, kept, plan)["matches"])
        kept[0]["x"] = "500"
        self.assertFalse(d.compare(self.rows, kept, plan)["matches"])

    def test_no_silent_shape_changes(self):
        data = deepcopy(self.data)
        data["measurements"].reverse()
        self.assertEqual(d.compare(self.rows, data, self.plan)["errors"], {"order": 12})
        plan = {**self.plan, "ordered": False}
        self.assertTrue(d.compare(self.rows, data, plan)["matches"])
        data["measurements"] = [None, {}, {"id": False}]
        r = d.compare(self.rows, data, plan, limit=2)
        self.assertEqual(r["errors"], {"unexpected_id": 3, "absent_id": 12})
        self.assertEqual(len(r["examples"]), 2)
        self.assertEqual(r["omitted_examples"], 13)
        with self.assertRaises(Error):
            d.compare(self.rows, {"measurements": False}, plan)
        with self.assertRaises(Error):
            d.compare(self.rows + [self.rows[0]], data, plan)

    def test_plan_is_explicit(self):
        fields = self.plan["fields"]
        for change in [
            {"rows": 1},
            {"id": "id"},
            {"take": "null"},
            {"ordered": 4},
            {"value_type": "binary"},
            {"rows": "/bad~2"},
            {"states": {"duplicate": "keep"}},
            {"counts": {"bad": "/x"}},
            {"fields": {**fields, "/missing_field": "/unknown"}},
            {"fields": {**fields, "/raw": "/outcome"}},
            {"fields": {k: v for k, v in fields.items() if k != "/unit"}},
        ]:
            with self.subTest(change=change), self.assertRaises(Error):
                d.compare(self.rows, self.data, {**self.plan, **change})
        for raw in [b'{"id":1,"id":2}', b"NaN", b"Infinity"]:
            with self.assertRaises(Error):
                d.load(raw)
        self.assertIs(d.get({"a": [1]}, "/a/01"), d.ABSENT)
        self.assertEqual(d.get({"a/b": [{"~": "x"}]}, "/a~1b/0/~0"), "x")

    def test_counts_match_own_scope(self):
        plan = {
            **self.plan,
            "counts": {"observations": "/n", "delivered": "/m", "duplicate": "/copies"},
        }
        data = {**self.data, "n": 12, "m": 12, "copies": 1}
        self.assertTrue(d.compare(self.rows, data, plan)["matches"])
        for actual in [True, "1", 0]:
            altered = {**data, "copies": actual}
            self.assertEqual(
                d.compare(self.rows, altered, plan)["errors"], {"report_count": 1}
            )

    def test_every_cell_value_and_state(self):
        for i in range(12):
            for key, value in (
                ("as_printed", "X"),
                ("outcome", "other"),
                ("area", "bad"),
                ("codes", None),
            ):
                data = deepcopy(self.data)
                data["measurements"][i][key] = value
                r = d.compare(self.rows, data, self.plan)
                self.assertEqual(r["errors"], {"field_mismatch": 1})
                self.assertEqual(r["examples"][0]["cell"], f"/main/{i}/reading")


class ReplayTests(unittest.TestCase):
    def test_published_commands(self):
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp) / "out"
            parts = [
                "long",
                str(A / "notice.rules.json"),
                str(out),
                "main=" + str(A / "notice.csv"),
                "--repairs",
                str(A / "notice.repairs.json"),
            ]
            with (
                redirect_stdout(io.StringIO()) as capture,
                redirect_stderr(io.StringIO()),
            ):
                self.assertEqual(t.main(["run", *parts]), 0)
                self.assertEqual(json.loads(capture.getvalue())["physical_repairs"], 6)
                self.assertEqual(t.main(["check", *parts]), 0)
                self.assertEqual(t.main(["run", *parts]), 2)
                self.assertEqual(t.main(["check", *parts[:-2]]), 2)
                cells = out / "cells.json"
                desired = Path(temp) / "example.json"
                desired.write_bytes(pack(demo.example(d.load(cells.read_bytes()))))
                args = list(map(str, [cells, desired, A / "notice.delivery.json"]))
                self.assertEqual(d.main(args), 0)
                desired.write_bytes(pack({"measurements": []}))
                self.assertEqual(d.main(args), 1)
                desired.write_bytes(b'{"x":1,"x":1}')
                self.assertEqual(d.main(args), 2)
            with self.assertRaises(Error):
                t.verify(
                    out, "long", P, {"main": (".csv", B.replace(b"A:12", b"A:99"))}, D
                )
            for path in [
                "audit/clean.json",
                "changes.json",
                "cells.json",
                "inputs/001.csv",
                "audit/report.json",
                "policy.json",
                "impact.json",
                "baseline.json",
                "manifest.json",
            ]:
                p = out / path
                data = p.read_bytes()
                p.write_bytes(data + b" ")
                with self.assertRaisesRegex(Error, "replay mismatch"):
                    t.verify(out, *ARGS)
                p.write_bytes(data)
            (out / "unexpected").write_text("unlisted", encoding="utf8")
            with self.assertRaises(Error):
                t.verify(out, *ARGS)

    def test_no_partial_outputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "out"
            with self.assertRaises(Error):
                t.run(target, *ARGS[:3], pack([{"set": "x"}]))
            self.assertFalse(target.exists())
            target.mkdir()
            (target / "keep").write_bytes(b"user")
            with self.assertRaises(Error):
                t.run(target, *ARGS)
            self.assertEqual((target / "keep").read_bytes(), b"user")


if __name__ == "__main__":
    unittest.main()
