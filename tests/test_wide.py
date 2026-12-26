"""Independent expectations for reversible import of synthetic wide tables."""

from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
import csv
import importlib
import io
import json
from pathlib import Path
import random
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1] / "skills" / "measure-ledger"
sys.path.insert(0, str(ROOT / "scripts"))
wide = importlib.import_module("wide")
demo = importlib.import_module("demo_wide")
A = ROOT / "assets"
PLAN = A / "wide.plan.json"
CONFIG = PLAN.read_bytes()
INPUTS = [
    "bulletin=" + str(A / "bulletin.csv"),
    "supplement=" + str(A / "supplement.json"),
]
SOURCES = wide.supplied(INPUTS)
ACTIONS = dict(keep=9, duplicate=3, conflict=2, missing=7, review=2, exclude=4)


def lines(data):
    return [json.loads(row) for row in data.splitlines()]


class ExampleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.files, cls.summary = wide.assemble(CONFIG, SOURCES)
        cls.cells = lines(cls.files["cells.jsonl"])
        cls.journal = lines(cls.files["audit/ledger.jsonl"])
        cls.columns = json.loads(cls.files["columns.json"])
        cls.clean = json.loads(cls.files["audit/clean.json"])
        cls.report = json.loads(cls.files["audit/report.json"])

    def test_physical_coverage(self):
        self.assertEqual(self.summary["rows"], 9)
        self.assertEqual(self.summary["checked_cells"], 27)
        self.assertEqual(self.summary["actions"], ACTIONS)
        self.assertEqual(len(self.cells), 27)
        self.assertEqual(len(self.journal), 27)
        self.assertEqual(len(self.clean), 9)
        self.assertEqual(
            [r["source"] for r in self.cells],
            [
                f"/{s}/{i}/{h}"
                for s, n, headers in (
                    ("bulletin", 5, ("均值~1MW", "峰值 kW", "利用率")),
                    ("supplement", 4, ("avg~0k~1W", "rate", "loss")),
                )
                for i in range(n)
                for h in headers
            ],
        )

    def test_independent_golden_table(self):
        actual = {
            (r["key"]["zone"], r["metric"], r["key"]["stat"]): (r["value"], r["unit"])
            for r in self.clean
        }
        self.assertEqual(
            actual,
            {
                ("001", "load", "mean"): ("620.0", "kW"),
                ("001", "load", "peak"): ("900.0", "kW"),
                ("002", "load", "peak"): ("75.0", "kW"),
                ("003", "load", "mean"): ("0.0", "kW"),
                ("003", "load", "peak"): ("0.0", "kW"),
                ("005", "load", "mean"): ("1200.0", "kW"),
                ("001", "utilization", "mean"): ("50", "%"),
                ("002", "utilization", "mean"): ("95", "%"),
                ("003", "utilization", "mean"): ("0", "%"),
            },
        )

    def test_traversal_in_both_directions(self):
        kept = {x["source"] for x in self.clean}
        for c in self.cells:
            original = self.journal[c["journal_row"] - 1]
            self.assertEqual(original["source"], c["source"])
            self.assertEqual(original["raw"]["reading"], c["raw"])
            if c["state"] in ("keep", "duplicate"):
                self.assertIn(c["representative"], kept)
            else:
                self.assertIsNone(c["representative"])
        self.assertEqual(self.cells[0]["representative"], "/supplement/0/avg~0k~1W")
        self.assertEqual(self.cells[19]["representative"], "/bulletin/1/利用率")

    def test_values_and_spans_survive_the_conversion(self):
        self.assertEqual(self.cells[0]["location"], "L2-3")
        self.assertEqual(self.cells[3]["location"], "L4")
        self.assertEqual(self.cells[-1]["location"], "/3")
        self.assertEqual(self.cells[0]["raw"], "0.620")
        self.assertEqual(self.cells[12]["raw"], "１．２")
        self.assertEqual(self.cells[-3]["raw"], "1.25e1")
        self.assertEqual([r["raw"] for r in self.cells[17::3]], [None, " ", "", None])
        self.assertEqual(self.files["inputs/001.csv"], SOURCES["bulletin"][1])
        self.assertEqual(self.files["inputs/002.json"], SOURCES["supplement"][1])

    def test_rounded_conflict(self):
        bad = [r for r in self.cells if r["state"] == "conflict"]
        self.assertEqual([r["display"] for r in bad], ["40.0", "40.0"])
        self.assertEqual([r["exact"] for r in bad], ["40041/1000", "20021/500"])
        self.assertEqual(bad[0]["group"], bad[1]["group"])

    def test_missing_is_orthogonal_to_exclusion(self):
        self.assertEqual(self.summary["all_missing_columns"], [["supplement", "loss"]])
        loss = self.columns[-1]
        self.assertEqual(loss["missing_count"], loss["denominator"])
        self.assertEqual(loss["states"]["missing"], 3)
        self.assertEqual(loss["states"]["exclude"], 1)
        self.assertEqual(
            self.report["missing_reasons"],
            dict(blank=5, not_recorded=1, not_detected=2),
        )
        self.assertEqual(sum(c["missing_count"] for c in self.columns), 8)
        self.assertEqual(self.report["actions"]["missing"], 7)
        self.assertCountEqual(self.cells[-3]["issues"], ["qc_exclude", "unknown_unit"])

    def test_experiment(self):
        trials = demo.compare()["checks"]
        self.assertTrue(all(t["count_ok"] for t in trials.values()))
        self.assertEqual(sum(t["coordinates_ok"] for t in trials.values()), 3)
        self.assertEqual(
            [k for k, t in trials.items() if t["source_ok"]], ["unchanged"]
        )

    def test_mutations_cannot_hide_in_totals(self):
        r, targets, specs = wide.settings(CONFIG)
        tables = [wide.prepare(s, targets, *SOURCES[s["id"]]) for s in specs]
        for key, value in (
            ("zone", "01"),
            ("stat", "mean"),
            ("uom", "MW"),
            ("flag", "P"),
            ("reading", "900.00"),
            ("cell", "/elsewhere"),
        ):
            with self.subTest(key=key):
                rows = deepcopy(self.journal)
                rows[0]["raw"][key] = value
                with self.assertRaises(wide.InputError):
                    wide.reverse(tables, r, rows, self.report)
        for key in ("actions", "missing_reasons", "issue_events", "change_events"):
            with self.subTest(report=key):
                with self.assertRaises(wide.InputError):
                    wide.reverse(
                        tables, r, self.journal, dict(self.report, **{key: {}})
                    )
        with self.assertRaisesRegex(wide.InputError, "absent"):
            wide.reverse(tables, r, self.journal[:-1], self.report)

    def test_column_reordering_retains_credit_and_decisions(self):
        rng = random.Random(786)
        source = list(csv.reader(io.StringIO(SOURCES["bulletin"][1].decode())))
        for _ in range(16):
            order = list(range(len(source[0])))
            rng.shuffle(order)
            out = io.StringIO(newline="")
            csv.writer(out).writerows([[r[j] for j in order] for r in source])
            files, summary = wide.assemble(
                CONFIG, dict(SOURCES, bulletin=(".csv", out.getvalue().encode()))
            )
            self.assertEqual(summary["actions"], ACTIONS)
            self.assertEqual(files["audit/clean.json"], self.files["audit/clean.json"])
            physical = [x["column"] for x in lines(files["cells.jsonl"])[:3]]
            self.assertEqual(physical, [source[0][i] for i in order if i in {1, 2, 3}])


def one_sheet():
    return {
        "rules": {
            "keys": ["site"],
            "source": "ref",
            "metric": "what",
            "value": "reading",
            "unit": "unit",
            "metrics": {"distance": {"target": "m", "units": {"cm": "1/100"}}},
        },
        "sheets": [
            {
                "id": "one",
                "bind": {"site": {"column": "id"}, "unit": {"literal": "cm"}},
                "measures": [
                    {
                        "column": "长度",
                        "bind": {"what": {"literal": "distance"}},
                        "basis": "Synthetic heading D",
                    }
                ],
            }
        ],
    }


SIMPLE = "id,长度\n01,200\n".encode()


def build(plan=None, data=SIMPLE, ext=".csv"):
    original = one_sheet() if plan is None else plan
    return wide.assemble(wide.encoded(original), {"one": (ext, data)})


class ShapeTests(unittest.TestCase):
    def test_encoding_and_delimiter_matrix(self):
        for enc in ("utf-8", "utf-8-sig", "utf-16", "gb18030"):
            for sep in ("\t", ",", ";", "|"):
                with self.subTest(encoding=enc, sep=sep):
                    p = one_sheet()
                    p["sheets"][0].update(encoding=enc, delimiter=sep)
                    raw = SIMPLE.decode().replace(",", sep).encode(enc)
                    files, _ = build(p, raw)
                    self.assertEqual(files["inputs/001.csv"], raw)
                    output = json.loads(files["audit/clean.json"])
                    self.assertEqual(output[0]["exact"], "2")
                    self.assertEqual(output[0]["key"]["site"], "01")
        files, _ = build(data=SIMPLE.replace(b",", b"\t"), ext=".tsv")
        self.assertEqual(json.loads(files["audit/clean.json"])[0]["value"], "2")

    def test_no_alternative_reading_in_all_missing_table(self):
        files, summary = build(data="id,长度\n01,\n02, \n".encode())
        self.assertFalse(summary["has_usable_values"])
        self.assertEqual(summary["actions"]["missing"], 2)
        self.assertEqual(json.loads(files["audit/clean.json"]), [])
        self.assertEqual(summary["all_missing_columns"], [["one", "长度"]])

    def test_per_row_metric_and_unit(self):
        p = one_sheet()
        spec = p["sheets"][0]
        spec["bind"]["unit"] = {"column": "u"}
        spec["measures"][0]["bind"]["what"] = {"column": "m"}
        data = "id,长度,m,u\n1,200,distance,cm\n1,2,distance,m\n1,3,other,m\n"
        _, result = build(p, data.encode())
        self.assertEqual(result["actions"]["keep"], 1)
        self.assertEqual(result["actions"]["duplicate"], 1)
        self.assertEqual(result["actions"]["review"], 1)

    def test_missing_extra_or_ambiguous_headers_and_bad_records(self):
        for data in (
            "",
            "id,长度\n",
            "id,\n1,4",
            "id,长度,长度\n1,1,2",
            "id,长度\n1",
            "id,长度\n1,2,3",
            "id,其他\n1,2",
            "id,长度,extra\n1,2,3",
            'id,长度\n1,"unterminated',
            "id,长\ufffd\n1,2",
            "id,长度\n\0,3",
            "id,长度\n\n1,2",
        ):
            with self.subTest(case=data), self.assertRaises((ValueError, csv.Error)):
                build(data=data.encode())
        with self.assertRaises(UnicodeDecodeError):
            build(data=SIMPLE.decode().encode("gb18030"))

    def test_invalid_json_input(self):
        for data in (
            "[]",
            "[{}]",
            "{}",
            "[null]",
            '[{"id":"1","长度":3},{}]',
            '[{"id":"1","长度":3,"id":"2"}]',
            '[{"id":"1","长度":3,"":"2"}]',
            '[{"id":"1","长度":3,"x":"2"}]',
            '[{"id":"1","长度":NaN}]',
            '[{"id":"1","长度":null},{"id":"2"}]',
            '[{"id":"1","长度":true}]',
            '[{"id":"1","长度":[1]}]',
            '[{"id":"1","长度":{"nested":1}}]',
        ):
            with self.subTest(case=data), self.assertRaises(ValueError):
                build(data=data.encode(), ext=".json")

    def test_json_numeric_spelling_and_key_order(self):
        data = '[{"id":"01","长度":200.000},{"长度":1.5e-3,"id":"02"}]'
        files, _ = build(data=data.encode(), ext=".json")
        self.assertEqual(
            [c["raw"] for c in lines(files["cells.jsonl"])], ["200.000", "1.5e-3"]
        )
        plan = one_sheet()
        plan["sheets"][0]["delimiter"] = ","
        with self.assertRaisesRegex(wide.InputError, "JSON"):
            build(plan, data.encode(), ".json")

    def test_bad_roles(self):
        p = one_sheet()
        defaults = p["sheets"][0]
        ms = defaults["measures"]
        for update in (
            {"ignore": {"长度": "No"}},
            {"ignore": {"id": "No"}},
            {"ignore": {"n": ""}},
            {"ignore": {"n": "unavailable"}},
            {"ignore": []},
            {"measures": []},
            {"measures": ms + ms},
            {"measures": [dict(ms[0], basis=" ")]},
            {"measures": [dict(ms[0], column=" 长度")]},
            {"measures": [dict(ms[0], bind={"site": {"literal": "1"}})]},
            {"bind": []},
            {"bind": {}},
            {"bind": dict(defaults["bind"], site={"column": "长度"})},
            {"bind": dict(defaults["bind"], site={"column": "id", "literal": "1"})},
            {"bind": dict(defaults["bind"], site={"literal": 1})},
            {"bind": dict(defaults["bind"], site={"column": ""})},
            {"bind": dict(defaults["bind"], reading={"column": "长度"})},
            {"id": "bad/path"},
            {"path": "unrequested.csv"},
        ):
            with self.subTest(case=update), self.assertRaises(wide.InputError):
                build(dict(p, sheets=[dict(defaults, **update)]))

    def test_plan_and_source_disagreements(self):
        p = one_sheet()
        no_source = deepcopy(p)
        del no_source["rules"]["source"]
        for plan in (
            {},
            no_source,
            dict(p, sheets=[]),
            dict(p, sheets=p["sheets"] * 2),
            dict(p, rules=dict(p["rules"], delimiter=",")),
            dict(p, unknown=True),
        ):
            with self.subTest(case=plan), self.assertRaises(wide.InputError):
                build(plan)
        with self.assertRaisesRegex(wide.InputError, "table IDs"):
            wide.assemble(CONFIG, dict(SOURCES, unexpected=(".csv", SIMPLE)))
        with self.assertRaisesRegex(wide.InputError, "duplicate key"):
            wide.assemble(b'{"rules": {}, "rules": {}}', {})
        with self.assertRaises(wide.InputError):
            build(ext=".xlsx")


class BundleTests(unittest.TestCase):
    def setUp(self):
        wd = tempfile.TemporaryDirectory()
        self.addCleanup(wd.cleanup)
        self.tmp = Path(wd.name).resolve()
        self.dest = self.tmp / "example"

    def cli(self, *args, expected=0):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = wide.main([str(a) for a in args])
        self.assertEqual(code, expected, (out.getvalue(), err.getvalue()))
        if code:
            self.assertEqual(out.getvalue(), "")
            self.assertIn("Stopped", err.getvalue())
            return err.getvalue()
        self.assertEqual(err.getvalue(), "")
        return json.loads(out.getvalue())

    def test_cli_and_nested_replay(self):
        previews = self.cli("inspect", *INPUTS)
        self.assertEqual([p["rows"] for p in previews], [5, 4])
        self.assertEqual(previews[1]["empty_or_null"]["loss"], 4)
        self.assertNotIn("0.620", str(previews))
        r = self.cli("run", PLAN, self.dest, *reversed(INPUTS))
        self.assertEqual(r["actions"], ACTIONS)
        self.assertEqual(self.cli("check", self.dest), r)
        self.assertEqual(
            self.cli(
                "check",
                self.dest,
                "--plan",
                PLAN,
                "--table",
                INPUTS[0],
                "--table",
                INPUTS[1],
            ),
            r,
        )
        self.assertEqual(wide.ledger.verify(self.dest / "audit")["actions"], ACTIONS)
        self.assertIn("exists", self.cli("run", PLAN, self.dest, *INPUTS, expected=2))
        self.assertEqual(wide.verify(self.dest), r)

    def test_inspect_custom(self):
        p = self.tmp / "input name=a.csv"
        p.write_bytes(SIMPLE.decode().replace(",", "\t").encode("utf-16"))
        preview = self.cli(
            "inspect", "--encoding", "utf-16", "--delimiter", "tab", f"a={p}"
        )
        self.assertEqual(preview[0]["headers"], ["id", "长度"])
        self.cli("inspect", f"b={p}", expected=2)
        self.cli("inspect", "unnamed", expected=2)
        self.cli("inspect", "a=bad.file", expected=2)
        self.cli("inspect", "a=absent.csv", expected=2)
        self.cli("inspect", INPUTS[0], INPUTS[0], expected=2)

    def test_independent_originals(self):
        wide.run(CONFIG, SOURCES, self.dest)
        with self.assertRaisesRegex(wide.InputError, "plan differs"):
            wide.verify(self.dest, config=CONFIG + b"\n")
        with self.assertRaisesRegex(wide.InputError, "source set differs"):
            wide.verify(self.dest, sources=dict(SOURCES, bulletin=(".csv", SIMPLE)))
        self.cli("check", self.dest, "--table", INPUTS[0], expected=2)

    def test_every_saved_file_participates(self):
        wide.run(CONFIG, SOURCES, self.dest)
        for p in self.dest.rglob("*"):
            if p.is_file():
                with self.subTest(file=p.name):
                    saved = p.read_bytes()
                    p.write_bytes(saved + b" ")
                    with self.assertRaises((ValueError, csv.Error)):
                        wide.verify(self.dest)
                    p.write_bytes(saved)
        self.assertEqual(wide.verify(self.dest)["actions"], ACTIONS)

    def test_rewriting_manifest_cannot_hide_altered_output(self):
        wide.run(CONFIG, SOURCES, self.dest)
        path = self.dest / "cells.jsonl"
        path.write_bytes(path.read_bytes().replace(b'"raw":"0.620"', b'"raw":"0.621"'))
        manifest = self.dest / "manifest.json"
        meta = json.loads(manifest.read_bytes())
        meta["files"]["cells.jsonl"] = wide.ledger.digest(path.read_bytes())
        manifest.write_bytes(wide.encoded(meta, pretty=True))
        with self.assertRaisesRegex(wide.InputError, "cells.jsonl"):
            wide.verify(self.dest)

    def test_unexpected_files(self):
        wide.run(CONFIG, SOURCES, self.dest)
        (self.dest / "extra").write_bytes(b"")
        self.assertIn("additional", self.cli("check", self.dest, expected=2))
        (self.dest / "inputs" / "001.json").write_bytes(b"[]")
        self.assertIn("ambiguous", self.cli("check", self.dest, expected=2))
        (self.dest / "nested").mkdir()
        self.assertIn("subdirectory", self.cli("check", self.dest, expected=2))

    def test_new_host_can_replay(self):
        with mock.patch.object(
            wide.ledger.platform, "python_version", return_value="3.10.0"
        ):
            wide.run(CONFIG, SOURCES, self.dest)
        self.assertEqual(wide.verify(self.dest)["actions"], ACTIONS)

    def test_failure_before_commit(self):
        with mock.patch.object(wide, "verify", side_effect=PermissionError()):
            self.cli("run", PLAN, self.dest, *INPUTS, expected=2)
        self.assertEqual(list(self.tmp.iterdir()), [])
        self.cli("run", PLAN, self.dest, INPUTS[1], expected=2)
        self.assertFalse(self.dest.exists())

    def test_link_refused(self):
        target = self.tmp / "user.csv"
        target.write_bytes(SIMPLE)
        alias = self.tmp / "link.csv"
        try:
            alias.symlink_to(target)
        except (OSError, NotImplementedError):
            self.skipTest("creating symbolic links is unavailable")
        with self.assertRaisesRegex(wide.InputError, "links"):
            wide.supplied([f"one={alias}"])
        wide.run(CONFIG, SOURCES, self.dest)
        (self.dest / "link.csv").symlink_to(target)
        with self.assertRaisesRegex(wide.InputError, "links"):
            wide.verify(self.dest)
        self.assertEqual(target.read_bytes(), SIMPLE)


if __name__ == "__main__":
    unittest.main()
