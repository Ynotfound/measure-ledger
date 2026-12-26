"""Synthetic source comparisons, independent arithmetic and replay tests."""

from collections import Counter
from copy import deepcopy
from fractions import Fraction as F
import contextlib
import io
import json
from pathlib import Path
import random
import sqlite3
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1] / "skills" / "join-audit"
sys.path.insert(0, str(ROOT / "scripts"))
import study  # noqa: E402
import claims  # noqa: E402
from reconcile import reconcile, validate_reconciliation  # noqa: E402
from contrast_report import render  # noqa: E402

sys.path.pop(0)


def config():
    return {
        "mode": "reconcile",
        "left": {"path": "source.csv"},
        "right": {"path": "replica.sqlite", "table": "sensor"},
        "key": {"run": "session"},
        "fields": {"area": {"right": "cm2", "unit": "m²", "right_scale": "1e-4"}, "arm": "lab"},
    }


def raw(a, b):
    return {
        "left": {"columns": ["run", "arm", "area"], "rows": a, "content_sha256": "a"},
        "right": {"columns": ["lab", "cm2", "session"], "rows": b, "content_sha256": "b"},
    }


def unit(p, a, b):
    return reconcile(p, raw(a, b))


class Reconciliation(unittest.TestCase):
    def test_report_shows_the_sample_for_each_mean(self):
        p = config()
        r, log = unit(p, [["A", "g", "2"], ["B", "g", "4"]], [["g", "20000", "A"]])
        page = render(p, r, log)
        for label in (
            "Left valid · n = 2",
            "Left paired · n = 1",
            "Right paired · n = 1",
            "Right valid · n = 1",
        ):
            self.assertIn(label, page)
        self.assertIn('aria-hidden="true">Finding</span>', page)
        self.assertNotIn("1 pairs", page)

    def test_report_disambiguates_rounded_axis(self):
        p = config()
        r, log = unit(p, [["U", "X", "5"]], [["X", "50001", "U"]])
        page = render(p, r, log)
        self.assertIn("from 5 to 50001/10000", page)
        self.assertIn("Exact value 1/10000", page)

    def test_no_paired_tolerance_claim_without_keys(self):
        p = config()
        del p["key"]
        r, log = unit(p, [["U", "X", "5"]], [["X", "50000", "U"]])
        page = render(p, r, log)
        self.assertNotIn("Absolute tolerance", page)
        self.assertNotIn("Unique pairs", page)
        self.assertIn("No paired estimate", page)

    def test_key_and_units(self):
        a = [["001", "G", "1"], ["002", "Z", "2.500"]]
        b = [["Z", "25000", "002"], ["G", "1.0e4", "001"]]
        r, log = unit(config(), a, b)
        self.assertEqual(r["status"], "equal")
        self.assertEqual([v["right"] for v in log], [[2], [1]])
        self.assertEqual(r["fields"]["area"]["means"]["gap"], "0")

    def test_key_types_and_zeroes(self):
        r, _ = unit(config(), [["007", "G", "1"]], [["G", "10000", "7"]])
        self.assertEqual(r["changed"], 2)
        self.assertEqual(r["fields"]["area"]["means"]["paired_n"], 0)
        self.assertEqual(r["status"], "different")

    def test_composite_order(self):
        p = config()
        p["key"]["arm"] = "lab"
        del p["fields"]["arm"]
        a = [["s", "1", "0.2"], ["s", "2", "0.1"]]
        b = [["2", "1000", "s"], ["1", "2000", "s"]]
        self.assertEqual(unit(p, a, b)[0]["exact"], 2)
        self.assertEqual(unit(config(), a, b)[0]["unpaired_for_review"], 4)

    def test_invalid_or_missing_key(self):
        r, log = unit(config(), [[None, "g", "3"], [" ", "g", "4"]], [["g", "100", ""]])
        self.assertEqual(r["unpaired_for_review"], 3)
        self.assertEqual(len(log), 3)
        self.assertEqual(r["status"], "needs_review")
        self.assertIsNone(r["fields"]["area"]["means"]["parts"])

    def test_conflict_with_unknown_cells(self):
        a = [["u", "A", "infinite"], ["v", "", "3"]]
        b = [["B", "100", "u"], [None, "50000", "v"]]
        r, log = unit(config(), a, b)
        self.assertEqual(r["unresolved_pair_cells"], 2)
        self.assertEqual(r["status"], "needs_review")
        self.assertEqual(r["changed"], 2)
        self.assertEqual(log[0]["differences"]["area"]["left"], "invalid")
        self.assertEqual(r["fields"]["area"]["means"]["paired_n"], 1)

    def test_counts_both_sides_even_for_a_single_key(self):
        r, g = unit(config(), [["k", "R", "2"]] * 1200, [["R", "20", "k"]] * 1300)
        self.assertEqual(len(g), 1)
        self.assertEqual(r["unpaired_for_review"], 2500)
        self.assertEqual(r["fields"]["area"]["means"]["paired_n"], 0)
        self.assertEqual(r["accounting"]["right"]["ambiguous"], 1300)

    def test_tolerance_boundary_keeps_original_contrast(self):
        p = config()
        p["fields"]["area"]["atol"] = "0.01"
        a = [["one", "X", "1.0"]]
        r, _ = unit(p, a, [["X", "9900", "one"]])
        self.assertEqual(r["status"], "within_tolerance")
        self.assertEqual(r["fields"]["area"]["means"]["gap"], "-1/100")
        r, _ = unit(p, a, [["X", "9899.999999999999", "one"]])
        self.assertEqual(r["status"], "different")

    def test_multiset_never_infers_identity(self):
        p = config()
        del p["key"]
        a = [["A", "N", "3"], ["B", "N", "3"], ["C", "S", "2"]]
        b = [["S", "20000", "X"], ["N", "30000", "Y"], ["S", "20000", "Z"]]
        r, _ = unit(p, a, b)
        self.assertEqual((r["exact"], r["changed"]), (2, 2))
        self.assertEqual(r["sources"]["left"]["omitted"], ["run"])
        self.assertIsNone(r["fields"]["area"]["means"]["parts"])
        self.assertEqual(r["accounting"]["right"]["right_only"], 1)
        self.assertEqual(r["accounting"]["left"]["left_only"], 1)

    def test_multiset_marks_incomplete(self):
        p = config()
        del p["key"]
        p["missing"] = ["-999"]
        r, log = unit(p, [["s", "U", "-999"]], [["U", None, "s"]])
        self.assertEqual(r["status"], "needs_review")
        self.assertEqual(r["exact"], 0)
        self.assertEqual(len(log), 2)

    def test_absent_value_on_both_sides(self):
        r, _ = unit(config(), [["a", "x", ""]], [["x", None, "a"]])
        self.assertIsNone(r["fields"]["area"]["means"]["gap"])
        self.assertEqual(r["status"], "needs_review")
        self.assertEqual(r["exact"], 0)

    def test_empty_is_not_equal(self):
        r, _ = unit(config(), [], [])
        self.assertEqual(r["status"], "empty_source")
        self.assertIsNone(r["fields"]["area"]["means"]["left_mean"])

    def test_schema_errors(self):
        p = config()
        for part in [
            {"key": {}},
            {"fields": {}},
            {"digits": True},
            {"mode": "unspecified"},
            {"fields": {"run": "t"}},
            {"fields": {"arm": "session"}},
            {"fields": {"color": "lab", "arm": "lab"}},
            {"missing": "!"},
            {"x": {}},
        ]:
            with self.subTest(part=part), self.assertRaises(ValueError):
                validate_reconciliation({**p, **part})
        for bad in [
            {"left_scale": 0},
            {"right_scale": -1},
            {"atol": "-1e-24"},
            {"atol": True},
            {"atol": " 0.2 "},
            {"right": ""},
            {"scale": "bad"},
        ]:
            t = deepcopy(p)
            t["fields"]["area"].update(bad)
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate_reconciliation(t)

    def test_tolerance_requires_a_key(self):
        p = config()
        del p["key"]
        p["fields"]["area"]["atol"] = 1
        with self.assertRaises(ValueError):
            validate_reconciliation(p)

    def test_unknown_name(self):
        p = config()
        p["fields"]["color"] = "colour"
        with self.assertRaisesRegex(ValueError, "lacks fields"):
            unit(p, [], [])

    def test_independent_bag_intersection(self):
        rng = random.Random(413)
        p = config()
        del p["key"]
        for _ in range(80):
            a, b = [
                [(rng.choice(["S", "E"]), rng.randint(-2, 3)) for j in range(rng.randint(1, 26))]
                for k in range(2)
            ]
            r, g = unit(
                p,
                [[str(i), x, str(v)] for i, (x, v) in enumerate(a)],
                [[x, str(v * 10000), str(i)] for i, (x, v) in enumerate(b)],
            )
            common = sum((Counter(a) & Counter(b)).values())
            self.assertEqual(r["exact"], common)
            self.assertEqual(r["changed"], len(a) + len(b) - 2 * common)
            self.assertEqual(r["status"] == "equal", Counter(a) == Counter(b))
            for k, items in [("left", a), ("right", b)]:
                self.assertEqual(sorted(i for z in g for i in z[k]), list(range(1, len(items) + 1)))

    def test_independent_mean_bridge(self):
        rng = random.Random(1123)
        for _ in range(140):
            a, b = [
                [
                    (str(rng.randrange(12)), rng.choice([None, rng.randint(-50, 70)]))
                    for j in range(rng.randint(2, 23))
                ]
                for k in range(2)
            ]
            r, log = unit(
                config(),
                [[i, "N", None if v is None else str(v)] for i, v in a],
                [["N", None if v is None else str(v * 10000), i] for i, v in b],
            )
            ca, cb = Counter(i for i, v in a), Counter(i for i, v in b)
            pairs = [
                (x, y)
                for i, x in a
                for j, y in b
                if i == j and ca[i] == cb[j] == 1 and x is not None and y is not None
            ]
            report = r["fields"]["area"]["means"]
            self.assertEqual(report["paired_n"], len(pairs))
            if pairs:
                diff = F(sum(y - x for x, y in pairs), len(pairs))
                self.assertEqual(F(report["parts"]["paired_revision"]), diff)
                self.assertEqual(sum(map(F, report["parts"].values())), F(report["gap"]))
            else:
                self.assertIsNone(report["parts"])
            valid_a = [x for i, x in a if x is not None]
            valid_b = [x for j, x in b if x is not None]
            if valid_a and valid_b:
                expected = F(sum(valid_b), len(valid_b)) - F(sum(valid_a), len(valid_a))
                self.assertEqual(F(report["gap"]), expected)
            for key, rows in [("left", a), ("right", b)]:
                self.assertEqual(sum(r["accounting"][key].values()), len(rows))
                self.assertEqual(
                    sorted(i for group in log for i in group[key]), list(range(1, len(rows) + 1))
                )

    def test_report_escapes_source_labels(self):
        p = config()
        p["title"] = "North <b>tag</b>"
        p["fields"]["area"]["unit"] = "cm & <m>"
        p["fields"]["test <tag>"] = "foreign"
        a = raw([["00", "X", "4", "private-value"]], [["Y", "1200", "00", "changed"]])
        a["left"]["columns"].append("test <tag>")
        a["right"]["columns"].append("foreign")
        r, log = reconcile(p, a)
        page = render(p, r, log)
        self.assertIn("North &lt;b&gt;", page)
        self.assertNotIn("private-value", page)
        self.assertNotIn("<tag>", page)
        self.assertIn("cm &amp; &lt;m&gt;", page)

    def test_two_different_key_definitions(self):
        a = [["s", "G", "1"], ["s", "Z", "1"]]
        b = [["G", "10000", "s"], ["Z", "10000", "s"]]
        self.assertEqual(unit(config(), a, b)[0]["status"], "needs_review")
        p = config()
        del p["key"]
        self.assertEqual(unit(p, a, b)[0]["status"], "equal")

    def test_rounding_never_decides_match(self):
        p = config()
        p["digits"] = 0
        a, b = [["K", "A", "2.01"]], [["A", "20200", "K"]]
        r, _ = unit(p, a, b)
        self.assertEqual(r["fields"]["area"]["means"]["gap"], "1/100")
        self.assertEqual(r["status"], "different")


class SourceFiles(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.output = self.folder / "report"
        self.plan = self.folder / "job.json"
        self.plan.write_text(json.dumps(config()), encoding="utf8")
        self.csv = self.folder / "source.csv"
        self.csv.write_text("run,arm,area\n002,H,0.3\n001,L,0.2\n", encoding="utf8")
        self.db = self.folder / "replica.sqlite"
        con = sqlite3.connect(self.db)
        try:
            con.execute(
                "create table sensor(session text primary key,lab text,cm2 integer) without rowid"
            )
            con.executemany(
                "insert into sensor values(?,?,?)", [("002", "H", 3000), ("001", "L", 2000)]
            )
            con.commit()
        finally:
            con.close()

    def invoke(self, *argv):
        self.stdout, self.stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(self.stdout), contextlib.redirect_stderr(self.stderr):
            result = study.main(list(map(str, argv)))
        return result

    def produce(self):
        self.assertEqual(self.invoke("run", self.plan, self.output), 0, self.stderr.getvalue())
        self.assertEqual(json.loads(self.stdout.getvalue())["exact"], 2)

    def test_source_index_for_two_file_types(self):
        self.produce()
        path = self.output / "locators.jsonl"
        index = [json.loads(line) for line in path.read_text("utf8").splitlines()]
        self.assertEqual(len(index), 4)
        self.assertEqual(index[0]["lines"], [2, 2])
        self.assertEqual(index[1]["primary_key"], ["002"])
        self.assertEqual(index[1]["types"], ["str"])
        self.assertEqual(index[1]["record"], 2)
        self.assertEqual(index[0]["group"], index[1]["group"])
        path.write_text("[]\n", encoding="utf8")
        self.assertEqual(self.invoke("verify", self.output), 2)

    def test_lines_include_header_and_multiline_fields(self):
        self.csv.write_bytes(b'"run","arm","area"\r\n002,"H\r\nK",0.3\r\n001,L,0.2\r\n')
        self.assertEqual(self.invoke("run", self.plan, self.output), 0)
        left = json.loads((self.output / "left.json").read_text("utf8"))
        self.assertEqual(left["locators"], [{"lines": [2, 3]}, {"lines": [4, 4]}])
        counts = json.loads(self.stdout.getvalue())["change_counts"]
        self.assertEqual(counts, {"revised": 1, "left_only": 0, "right_only": 0})

    def make_source(self, ddl, statement):
        db = self.folder / "ident.db"
        con = sqlite3.connect(db)
        try:
            con.execute(ddl)
            con.execute(statement)
            con.commit()
        finally:
            con.close()
        return study.snapshot(db, "q")

    def test_shadowed_rowid_and_sorting(self):
        t = self.make_source(
            "create table q(RowID text, thing text)",
            "insert into q(_rowid_,RowID,thing) values(-4,'z','x'),(9007199254740993,'a','b')",
        )
        self.assertEqual(t["rowid_alias"], "_rowid_")
        self.assertEqual(t["locators"], [{"rowid": "9007199254740993"}, {"rowid": "-4"}])
        self.assertEqual(t["rows"][0], ["a", "b"])

    def test_composite_storage_key(self):
        t = self.make_source(
            "create table q(y text, x, primary key(x,y)) without rowid",
            "insert into q values ('a', 1),('a','1')",
        )
        self.assertEqual(t["primary_key"], ["x", "y"])
        self.assertEqual(t["locators"][0], {"primary_key": ["1", "a"], "types": ["int", "str"]})
        self.assertEqual(t["locators"][1]["types"], ["str", "str"])

    def test_no_valid_rowid_alias(self):
        t = self.make_source(
            "create table q(rowid text, _rowid_ int, oid int)", "insert into q values ('a',4,5)"
        )
        self.assertIsNone(t["rowid_alias"])
        self.assertEqual(t["locators"], [{"snapshot_only": True}])

    def test_revised_and_one_sided_keys(self):
        p = config()
        r, log = unit(
            p,
            [["a", "A", "1"], ["b", "B", "2"], ["x", "Z", "9"]],
            [["C", "10000", "a"], ["Z", "80000", "x"], ["Q", "0", "q"]],
        )
        self.assertEqual(r["changed"], 4)
        self.assertEqual(r["change_counts"], {"left_only": 1, "right_only": 1, "revised": 2})
        self.assertIn("Revised pairs 2 · Left only 1 · Right only 1", render(p, r, log))
        self.assertEqual(claims.expected(r, {"stat": "revised"}), 2)
        del p["key"]
        other, _ = unit(p, [["X", "Q", "1"]] * 3, [["Q", "10000", "R"]])
        self.assertEqual(other["change_counts"], {"left_only": 2, "right_only": 0})
        self.assertEqual(claims.expected(other, {"stat": "left_only"}), 2)
        self.assertNotIn("revised", other["change_counts"])

    def test_e2e(self):
        orig = self.db.read_bytes()
        self.produce()
        self.assertEqual(
            self.invoke("verify", self.output, "--original", self.plan), 0, self.stderr.getvalue()
        )
        self.assertEqual(self.db.read_bytes(), orig)
        groups = [json.loads(s) for s in (self.output / "groups.jsonl").read_text("utf8").splitlines()]
        self.assertEqual([g["right"] for g in groups], [[2], [1]])

    def test_detect_corrupted_report_and_rebuild(self):
        self.produce()
        page = self.output / "report.html"
        saved = page.read_bytes()
        page.write_text("changed", encoding="utf8")
        self.assertEqual(self.invoke("verify", self.output), 2)
        recovered = self.folder / "restored"
        self.assertEqual(self.invoke("rebuild", self.output, recovered), 0)
        self.assertEqual((recovered / "report.html").read_bytes(), saved)
        self.assertEqual(self.invoke("verify", recovered, "--original", self.plan), 0)

    def test_reject_snapshot_edit(self):
        self.produce()
        file = self.output / "right.json"
        file.write_text(file.read_text("utf8").replace("3000", "5000"), encoding="utf8")
        self.assertEqual(self.invoke("verify", self.output), 2)
        self.assertEqual(self.invoke("rebuild", self.output, self.folder / "other"), 2)

    def test_reject_mismatched_source(self):
        self.produce()
        self.csv.write_text("run,arm,area\n001,W,0.9\n", encoding="utf8")
        self.assertEqual(self.invoke("verify", self.output), 0)
        self.assertEqual(self.invoke("verify", self.output, "--original", self.plan), 2)

    def test_cannot_write_twice(self):
        self.produce()
        saved = (self.output / "summary.json").read_bytes()
        self.assertEqual(self.invoke("run", self.plan, self.output), 2)
        self.assertEqual((self.output / "summary.json").read_bytes(), saved)

    def test_final_claims(self):
        self.assertEqual(self.invoke("reconcile-demo", self.output), 0)
        result, links = self.folder / "answer.json", self.folder / "links.json"
        result.write_text(json.dumps({"mean": 1.292, "delta": 0.144, "n": 7, "pending": 3}), "utf8")
        m = {"metric": "load"}
        rules = [
            {"target": ["mean"], "stat": "gap", "round": 3, **m},
            {"target": ["delta"], "stat": "paired_revision", "round": 3, **m},
            {"target": ["n"], "stat": "paired_n", **m},
            {"target": ["pending"], "stat": "unpaired_for_review"},
        ]
        links.write_text(json.dumps(rules), "utf8")
        self.assertEqual(claims.check(self.output, result, links)["passed"], 4)
        result.write_text(json.dumps({"mean": 1.292, "delta": 1.292, "n": 7, "pending": 3}), "utf8")
        self.assertEqual(claims.check(self.output, result, links)["passed"], 3)

    def test_average_without_pairs(self):
        self.csv.write_text("run,arm,area\n7,L,0.1\n", encoding="utf8")
        self.assertEqual(self.invoke("run", self.plan, self.output), 0)
        r = json.loads((self.output / "summary.json").read_text("utf8"))
        self.assertIsNone(claims.expected(r, {"metric": "area", "stat": "paired_revision"}))
        self.assertEqual(claims.expected(r, {"metric": "area", "stat": "gap"}), "3/20")
        with self.assertRaises(ValueError):
            claims.expected(r, {"metric": "area", "stat": "median"})
        with self.assertRaises(ValueError):
            claims.expected(r, {"metric": "area", "stat": "gap", "group": "U"})

    def test_demo_mean_gap(self):
        self.assertEqual(self.invoke("reconcile-demo", self.output), 0, self.stderr.getvalue())
        r = json.loads((self.output / "summary.json").read_text("utf8"))
        means = r["fields"]["load"]["means"]
        self.assertEqual(F(means["gap"]), F(1421, 1100))
        self.assertEqual(F(means["parts"]["paired_revision"]), F(101, 700))
        self.assertEqual(means["paired_n"], 7)
        self.assertEqual(r["unpaired_for_review"], 3)
        self.assertEqual(r["changed"], 5)

    def test_saved_code_reproduces(self):
        import subprocess

        self.produce()
        cp = subprocess.run(
            [
                sys.executable,
                "-I",
                "-B",
                "-c",
                "import sys,runpy; sys.path.insert(0,'code'); sys.argv=['study.py','verify','.']; "
                "runpy.run_path('code/study.py',run_name='__main__')",
            ],
            cwd=self.output,
            capture_output=True,
            timeout=20,
        )
        self.assertEqual(cp.returncode, 0, cp.stderr)


if __name__ == "__main__":
    unittest.main()
