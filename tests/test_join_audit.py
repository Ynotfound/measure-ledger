"""Executable contract for the Join Audit skill. Uses only temporary, synthetic files."""
from pathlib import Path
from fractions import Fraction
from decimal import Decimal
import csv
import json
import random
import sqlite3
import sys
import tempfile
import unittest
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[1] / "skills" / "join-audit"
sys.path.insert(0, str(ROOT / "scripts"))
import audit  # noqa: E402
import study  # noqa: E402
import claims  # noqa: E402
import tables  # noqa: E402
import plan  # noqa: E402
import publish  # noqa: E402
sys.path.pop(0)


def simple():
    return {"data": {"path": "events.csv"}, "metrics": {"x": {"unit": "V"}}}


def inputs(cols, rows):
    return {"data": {"columns": cols, "rows": rows}}


def single(numbers, p=None):
    data = inputs(["x"], [[s] for s in numbers])
    return audit.analyze(p or simple(), data)


def row(numbers):
    return single(numbers)[0]["metrics"]["x"]["groups"][0]


def demo():
    recipe = ROOT / "assets" / "plan.json"
    p = study.read_plan(recipe)
    return p, study.extract(recipe, p)


class Estimates(unittest.TestCase):
    def test_original_effect(self):
        summary, decisions, mapping = audit.analyze(*demo())
        self.assertEqual([summary[k] for k in ["total", "kept_any", "held_all", "raw_pairs"]], [14, 6, 8, 17])
        stat = summary["metrics"]["loss"]
        self.assertEqual([g["mean"] for g in stat["groups"]], [14, 13])
        self.assertEqual([g["expanded_mean"] for g in stat["groups"]], [14, 15])
        self.assertEqual(stat["changes"], [{"a": "Control", "b": "Pilot", "kind": "reversal",
                                             "gap": 1, "expanded_gap": -1}])
        self.assertEqual(mapping["buckets"][decisions[1]["bucket"]-1]["lookup_records"], [2, 3, 4])
        self.assertEqual(sum(stat["routes"].values()), 14)
        self.assertEqual(decisions[6]["cells"]["loss"]["route"], "missing")
        self.assertEqual([r["cells"]["loss"]["route"] for r in decisions[7:]],
                         ["conflicting_labels", "unknown_unit", "missing_key", "repeated_identity",
                          "repeated_identity", "unmatched", "out_of_range"])

    def test_empty(self):
        s, log, _ = single([])
        self.assertEqual((s["status"], len(log), s["metrics"]["x"]["groups"]), ("empty", 0, []))

    def test_unobserved(self):
        g = row([None, "", "not numeric"])
        self.assertEqual(g["n"], 0)
        self.assertIsNone(g["sum"])
        self.assertIsNone(g["mean"])

    def test_decimal_arithmetic(self):
        g = row(["0.1", "0.2", "3e-1", "-.6"])
        self.assertEqual(g["exact"]["sum"], "0")
        self.assertEqual(g["exact"]["median"], "3/20")

    def test_sample_statistics(self):
        g = row(["1", "3", "2", "-2"])
        self.assertEqual([g[k] for k in ["q1", "median", "q3"]], [0.25, 1.5, 2.25])
        self.assertAlmostEqual(g["sample_sd"]**2, 14/3)

    def test_single_and_constant(self):
        self.assertIsNone(row(["42"])["sample_sd"])
        self.assertEqual(row(["8", "8"])["sample_sd"], 0)
        self.assertEqual(row(["0"])["median"], 0)

    def test_markers_do_not_coerce_zero(self):
        p = simple()
        p["metrics"]["x"]["missing"] = ["-999"]
        m = single(["-999", "0", None, "N/A", "inf", "-1.2E-9", " 4"], p)[0]["metrics"]["x"]
        self.assertEqual(m["routes"], {"invalid_number": 3, "missing": 2, "ok": 2})

    def test_bounds_include_endpoints(self):
        p = simple()
        p["metrics"]["x"]["range"] = [-1, "2.50"]
        m = single(["-1", "2.5", "-1.001", "2.5001"], p)[0]["metrics"]["x"]
        self.assertEqual(m["routes"], {"out_of_range": 2, "ok": 2})

    def test_column_specific_missingness(self):
        p = simple()
        p["metrics"]["y"] = {"unit": "g"}
        s, _, _ = audit.analyze(p, inputs(["x", "y"], [["-1", ""], ["", "5"], ["3", "20"]]))
        self.assertEqual((s["kept_any"], s["kept_all"], s["held_all"]), (3, 1, 0))
        self.assertEqual(s["metrics"]["y"]["groups"][0]["sum"], 25)

    def test_reject_malformed_plan(self):
        for update in ({"digits": True}, {"trim": 1}, {"unknown": "x"}, {"metrics": {}},
                       {"missing": "NA"}, {"data": {"path": "a", "grain": ["id", "id"]}},
                       {"title": ""}, {"metrics": {"x": {"unit": "m", "range": [5, 1]}}},
                       {"metrics": {"x": {"unit": "m", "unit_field": "unit", "scale": {"m": 2}}}},
                       {"metrics": {"x": {"unit": "m", "scale": {"ft": -1}}}}):
            with self.subTest(update=update), self.assertRaises(ValueError):
                plan.validate(simple() | update)

    def test_unmapped_fields(self):
        with self.assertRaisesRegex(ValueError, "absent data fields"):
            audit.analyze(simple(), inputs(["xx"], [["1"]]))

    def test_no_nonfinite_or_unbounded_decimals(self):
        for bad in ["True", True, "nan", "1e-900", "1e10001", "3,000", "1 400", "1_000", "𐒠.𐒡"]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                plan.number(bad)


class Multiplicity(unittest.TestCase):
    def test_default_holds_equal_labels(self):
        p, snap = demo()
        del p["lookup"]["equal"]
        m = audit.analyze(p, snap)[0]["metrics"]["loss"]
        self.assertEqual((m["kept"], m["routes"]["repeated_label"]), (5, 2))

    def test_compound_keys_trim_and_nulls(self):
        p = simple()
        p.update(group="kind", lookup={"path":"l.csv", "on":{"id":"code", "site":"town"}})
        snapshots = inputs(["site", "id", "x"], [["X", "01", "4"], ["Y", "01 ", "3"], ["X", None, "0"]])
        snapshots["lookup"] = inputs(["code", "town", "kind"],
                                     [["01", "Y", "Red"], ["01", "X", "Blue"], [None, "X", "Blue"]])["data"]
        s = audit.analyze(p, snapshots)[0]
        self.assertEqual((s["kept_any"], s["lookup_without_key"]), (1, 1))
        p["trim"] = True
        s = audit.analyze(p, snapshots)[0]
        self.assertEqual([g["mean"] for g in s["metrics"]["x"]["groups"]], [4, 3])
        self.assertEqual(s["mapping"]["missing_key"], 1)

    def test_unlabeled_member(self):
        p, snap = demo()
        snap["lookup"]["rows"][2][1] = ""
        s = audit.analyze(p, snap)[0]
        self.assertEqual(s["mapping"]["missing_label"], 2)

    def test_identity_is_a_contract(self):
        p = simple()
        proxy = inputs(["id", "x"], [["A", "3"], ["A", "3"], ["", "8"]])
        self.assertEqual(audit.analyze(p, proxy)[0]["kept_any"], 3)
        p["data"]["grain"] = ["id"]
        routes = audit.analyze(p, proxy)[0]["metrics"]["x"]["routes"]
        self.assertEqual(routes, {"missing_identity": 1, "repeated_identity": 2})

    def test_tie_is_not_a_reversal(self):
        p, snap = demo()
        snap["data"]["rows"][1][2] = "21"
        changed = audit.analyze(p, snap)[0]["metrics"]["loss"]["changes"]
        self.assertEqual(changed[0]["kind"], "tie_change")

    def test_independent_weighted_oracle(self):
        rng = random.Random(937041)
        p = simple()
        p.update(group="label", lookup={"path":"labels.csv", "on":{"id":"tag"}, "equal":"fold"})
        for trial in range(160):
            values, assignment, copies = [], [], []
            for i in range(rng.randrange(3, 65)):
                values.append(rng.randint(-999, 999))
                assignment.append(rng.choice("ABC"))
                copies.append(rng.randint(1, 9))
            stations = [[str(i), tag] for i, tag in enumerate(assignment) for j in range(copies[i])]
            rng.shuffle(stations)
            measurements = [[str(i), str(x)] for i, x in enumerate(values)]
            rng.shuffle(measurements)
            snap = inputs(["id", "x"], measurements)
            snap["lookup"] = inputs(["tag", "label"], stations)["data"]
            s, trace, _ = audit.analyze(p, snap)
            self.assertEqual(s["raw_pairs"], sum(copies))
            self.assertEqual(len(trace), len(values))
            for bucket in s["metrics"]["x"]["groups"]:
                indices = [i for i, label in enumerate(assignment) if label == bucket["group"]]
                expanded = [values[i] for i in indices for j in range(copies[i])]
                self.assertEqual(Fraction(bucket["exact"]["mean"]),
                                 Fraction(sum(values[i] for i in indices), len(indices)))
                self.assertEqual(Fraction(bucket["exact"]["expanded_mean"]),
                                 Fraction(sum(expanded), len(expanded)))

    def test_high_fanout(self):
        p = simple()
        p.update(group="label", lookup={"path":"labels.csv", "on":{"id":"tag"}, "equal":"fold"})
        snap = inputs(["id", "x"], [["a", "8"]]*2500)
        snap["lookup"] = inputs(["tag", "label"], [["a", "R"]]*4000)["data"]
        s, rows, buckets = audit.analyze(p, snap)
        self.assertEqual((s["raw_pairs"],len(rows),len(buckets["buckets"])), (10_000_000,2500,1))
        self.assertEqual(s["metrics"]["x"]["groups"][0]["mean"], 8)


class Storage(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.base = Path(td.name)
        self.db = self.base / "study #1.sqlite3"
        self.csv = self.base / "events.csv"
        self.recipe = self.base / "plan.json"
        self.recipe.write_text(json.dumps(simple()), encoding="utf-8")
        self.csv.write_bytes(b'x,\xce\xb1\n4,"foo,bar"\n-7,"a\nb"\n')

    def _db(self, ddl):
        conn = sqlite3.connect(self.db)
        try:
            conn.executescript(ddl)
        finally:
            conn.close()

    def test_csv_multiline_utf8_bom(self):
        self.csv.write_bytes(b"\xef\xbb\xbf" + self.csv.read_bytes())
        data = tables.snapshot(self.csv)
        self.assertEqual(data["columns"], ["x", "α"])
        self.assertEqual(data["rows"], [["4", "foo,bar"], ["-7", "a\nb"]])
        self.assertNotIn("foo", str(tables.profile(data)))

    def test_tsv_header_only(self):
        f = self.base / 'data.TSV'
        f.write_bytes(b'x\ty\r\n')
        sample = tables.profile(tables.snapshot(f))
        self.assertEqual(sample["records"], 0)
        self.assertEqual(sample["fields"]["y"]["blank"], 0)

    def test_bad_csv(self):
        for data in (b"", b"x,x\n1,2", b"x,y\n1", b"x,\n1,2", b"\xff\n", b"x\n\x00", b'x\n"broken'):
            self.csv.write_bytes(data)
            with self.subTest(data=data), self.assertRaises((ValueError, csv.Error)):
                tables.snapshot(self.csv)

    def test_duplicate_json_key(self):
        self.recipe.write_bytes(b'{"x":1,"x":2}')
        with self.assertRaisesRegex(ValueError, "duplicate"):
            tables.read_json(self.recipe)

    def test_header_profile(self):
        self._db("CREATE TABLE t(a TEXT); INSERT INTO t VALUES(NULL),('id'),('id'),(' ');")
        profile = tables.profile(tables.snapshot(self.db, "t"))
        self.assertEqual(profile["fields"]["a"], {"null":1,"blank":1,"distinct_raw_nonnull":2})

    def test_sqlite_order_and_no_mutations(self):
        self._db('CREATE TABLE "My ""Table" (sensor TEXT PRIMARY KEY, x REAL) WITHOUT ROWID;'
                 'INSERT INTO "My ""Table" VALUES(\'B\', NULL), (\'A\', 10.5);')
        before = self.db.read_bytes()
        name = 'My "Table'
        self.assertEqual(tables.table_names(self.db), [name])
        snap = tables.snapshot(self.db, name)
        self.assertEqual(snap["rows"], [["A","10.5"], ["B",None]])
        self.assertEqual(before, self.db.read_bytes())

    def test_missing_table_does_not_create_database(self):
        with self.assertRaises(FileNotFoundError):
            tables.snapshot(self.db, "x")
        self.assertFalse(self.db.exists())

    def test_unknown_database_objects(self):
        self._db("CREATE TABLE data(x);CREATE VIEW q AS SELECT 1;")
        for name in ["q", "sqlite_schema", "absent"]:
            with self.subTest(name=name), self.assertRaises(ValueError):
                tables.snapshot(self.db, name)

    def test_blobs_and_active_journals(self):
        self._db("CREATE TABLE data(x);INSERT INTO data VALUES (x'00');")
        with self.assertRaisesRegex(ValueError, "BLOB"):
            tables.snapshot(self.db, 'data')
        Path(str(self.db)+"-wal").write_bytes(b"pending")
        with self.assertRaisesRegex(ValueError, "closed"):
            tables.snapshot(self.db, 'data')

    def test_cross_format_agreement(self):
        conn = sqlite3.connect(self.db)
        try:
            for table in ["runs", "meters"]:
                with (ROOT / "assets" / f"{table}.csv").open(encoding="utf-8", newline="") as f:
                    lines = list(csv.reader(f))
                cols = ", ".join(c + " TEXT" for c in lines[0])
                conn.execute(f"CREATE TABLE {table} ({cols})")
                params = ",".join("?" * len(lines[0]))
                conn.executemany(f"INSERT INTO {table} VALUES ({params})", lines[1:])
            conn.commit()
            self.assertEqual(conn.execute("SELECT count(*) FROM runs JOIN meters ON meter=station").fetchone()[0], 17)
        finally:
            conn.close()
        recipe, snap = demo()
        original = audit.analyze(recipe, snap)[0]
        recipe["data"].update(path=self.db.name, table="runs")
        recipe["lookup"].update(path=self.db.name, table="meters")
        db_result = audit.analyze(recipe, study.extract(self.recipe, recipe))[0]
        self.assertEqual(original, db_result)

    def _run(self):
        out = self.base / "out"
        p = study.read_plan(self.recipe)
        study.run(p, study.extract(self.recipe, p), out)
        return out

    def test_verify_original(self):
        out = self._run()
        self.assertTrue(study.verify(out, self.recipe)["compared_with_sources"])
        self.csv.write_bytes(self.csv.read_bytes().replace(b"-7",b"-6"))
        with self.assertRaisesRegex(ValueError, "source snapshot changed"):
            study.verify(out, self.recipe)
        self.assertFalse(study.verify(out)["compared_with_sources"])

    def test_protect_existing_folder(self):
        self._run()
        with self.assertRaises(FileExistsError):
            self._run()

    def test_each_managed_artifact_checked(self):
        out = self._run()
        for path in [x for x in out.rglob("*") if x.is_file()]:
            with self.subTest(path=path.name):
                original = path.read_bytes()
                path.write_bytes(original+b" ")
                with self.assertRaises(ValueError):
                    study.verify(out)
                path.write_bytes(original)
        self.assertTrue(study.verify(out)["recomputed"])

    def test_checkpoint_rebuild(self):
        out = self._run()
        (out / "report.html").unlink()
        self.csv.unlink()
        p, data, _ = study.checkpoint(out)
        rebuilt = self.base / "rebuilt"
        study.run(p, data, rebuilt)
        self.assertEqual((rebuilt/"manifest.json").read_bytes(), (out/"manifest.json").read_bytes())
        study.verify(rebuilt)

    def test_empty_input(self):
        self.csv.write_bytes(b"x\n")
        out = self._run()
        self.assertFalse((out/"range-01.svg").exists())
        self.assertEqual(tables.read_json(out/"summary.json")["status"], "empty")
        self.assertIn("No usable observations", (out/"report.html").read_text("utf-8"))
        study.verify(out)


class Display(unittest.TestCase):
    def test_markup_and_unicode_labels(self):
        p = simple() | {"group":"label","title":"A&B <test>"}
        s, log, mapping = audit.analyze(p, inputs(["label","x"], [["<b>试验</b>","8"],["&","-1e-5"]]))
        f = publish.report(p, s, log, mapping)
        for name in ["range-01.svg","report.html"]:
            self.assertIn("&lt;b&gt;试验&lt;/b&gt;", f[name])
            self.assertNotIn("<b>试验</b>", f[name])
        ET.fromstring(f["range-01.svg"])

    def test_distinct_axis_values(self):
        for points in [["0"],["-5","1"], ["0.00000000001","0.00000000003"],
                       ["8000000000000000000.001","8000000000000000000.002"]]:
            m = single(points)[0]["metrics"]["x"]
            doc = ET.fromstring(publish.chart("x", m, 2, False))
            labels = [t.text for t in doc.findall(".//{*}text") if t.get("text-anchor")=="middle"]
            self.assertEqual(len(set(labels)), 5)

    def test_multiple_metrics_distinct_labels(self):
        p = simple()
        p["metrics"]["b"] = {"unit":"s"}
        files = publish.report(p,*audit.analyze(p,inputs(["x","b"], [["1","2"]])))
        self.assertEqual(files["report.html"].count('id="name1"'),1)
        self.assertEqual(files["report.html"].count('id="name2"'),1)
        self.assertIn("range-02.svg",files)


class ClaimChecks(unittest.TestCase):
    def test_exact_bankers_rounding(self):
        self.assertTrue(claims.matches(Decimal("0.12"), "1/8", 2))
        self.assertTrue(claims.matches(Decimal("0.38"), "3/8", 2))
        self.assertFalse(claims.matches(Decimal("0.13"), "1/8", 2))
        self.assertTrue(claims.matches(Decimal("-1.254"), "-2509/2000", 3))

    def test_type_safety(self):
        for x in [False,"0",None]:
            self.assertFalse(claims.matches(x, 0))
        self.assertFalse(claims.matches(True, 1))
        self.assertTrue(claims.matches(None, None))
        self.assertFalse(claims.matches(0, None))

    def test_nested_paths(self):
        obj = {"x":[{"x.0":4}]}
        self.assertEqual(claims.traverse(obj, ["x", 0, "x.0"]),4)
        for key in ["x", False, -1, 1]:
            with self.assertRaises(ValueError):
                claims.traverse(obj, ["x", key])

    def test_integration(self):
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            out, result, links, case = [base/k for k in ["out", "value.json", "map.json", "task.json"]]
            study.run(*demo(), out)
            case.write_bytes(b'{"case_id":"art"}')
            fields = [dict(target=["measure",0,"m"], metric="loss", group="Pilot", stat="mean", round=2),
                      dict(target=["take"], metric="loss", stat="kept"),
                      dict(target=["count"], stat="total")]
            links.write_text(json.dumps(fields), encoding="utf8")
            answer = dict(case_id="art",measure=[dict(m=15)],take=6,count=14)
            result.write_text(json.dumps(answer), encoding="utf8")
            self.assertEqual(claims.check(out,result,links,case)["passed"], 2)
            answer["measure"][0]["m"]=13
            result.write_text(json.dumps(answer), encoding="utf8")
            self.assertEqual(claims.check(out,result,links,case)["failed"], [])
            links.write_text(json.dumps(fields+[fields[0]]), encoding="utf8")
            self.assertEqual(claims.check(out,result,links,case)["passed"], 3)
            case.write_bytes(b'{"case_id":"ART"}')
            with self.assertRaises(ValueError):
                claims.check(out,result,links,case)

    def test_no_empty_checks(self):
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            out = base/"out"
            study.run(*demo(), out)
            answer = base/"answer.json"
            answer.write_bytes(b'{}')
            links = base/"links.json"
            links.write_bytes(b'[]')
            with self.assertRaises(ValueError):
                claims.check(out,answer,links)
            links.write_bytes(b'[{"target":["missing"], "stat":"total"}]')
            self.assertEqual(claims.check(out,answer,links)["passed"],0)

    def test_large_offset_and_small_step(self):
        for exponent in [-90, -28, -9, -4, 0, 8, 22, 44, 60, 96]:
            for offset in [0, 17, 10**98, -10**60]:
                delta = Fraction(10)**exponent
                low, high = offset - 7*delta, offset + 11*delta
                lo,hi,labels,moved = publish.axis_labels(low,high)
                self.assertEqual(len(set(labels)),5)
                self.assertTrue(lo < low <= high < hi)
                self.assertTrue(all(Fraction(a)<Fraction(b) for a,b in zip(labels,labels[1:])))


if __name__ == "__main__":
    unittest.main()
