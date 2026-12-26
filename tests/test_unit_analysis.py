"""Regression tests for the unit-of-analysis skill, using fictional observations only."""

from pathlib import Path
import csv
import json
import sqlite3
import sys
import tempfile
import unittest
from xml.etree import ElementTree

HERE = Path(__file__).resolve().parents[1] / "skills" / "unit-of-analysis"
sys.path.insert(0, str(HERE / "scripts"))
try:
    import numpy as np
    from scipy import stats
    import ua_io as tables
    import ua_stats as calc
    import ua_view as view
    import units
    import compare_example
except ImportError as exc:
    if exc.name in {"numpy", "scipy"}:
        raise unittest.SkipTest("Install unit-of-analysis statistical dependencies") from exc
    raise
finally:
    sys.path.pop(0)


def arm(name, ys, ids=None):
    ids = ids if ids is not None else [name + str(i) for i in range(len(ys))]
    return [dict(id=k, g=name, y=y) for k, y in zip(ids, ys, strict=True)]


def observed(rows):
    return dict(
        rows=[dict(at="row:" + str(i), cells=r) for i, r in enumerate(rows)],
        fields=list(rows[0]),
        file="observations.json",
        sha256="0" * 64,
        meta={},
        format="json",
    )


def plan(**changes):
    p = dict(
        case_id="test",
        source={"path": "observations.json"},
        design="independent",
        group="g",
        groups=["A", "B"],
        unit_key=["id"],
        basis="One id per independently assembled item",
        outcomes=[dict(field="y", method="mean", unit="mm")],
    )
    return dict(p, **changes)


def out(rows, **changes):
    return calc.analyze(observed(rows), plan(**changes))["outcomes"][0]


ROWS = arm("A", [0, 1, 2, 3, 4]) + arm("B", [3, 4, 5, 6, 7])


class TestIdentity(unittest.TestCase):
    def test_synthetic_counterfactual(self):
        r = compare_example.compare()
        good, bad = r["device_model"], r["invalid_reading_model"]
        self.assertAlmostEqual(good["estimate"], 0.6)
        self.assertAlmostEqual(good["p"], 0.201070120315, places=10)
        self.assertAlmostEqual(bad["p"], 9.99575238245e-5, places=11)
        self.assertEqual(good["n_A"], 8)
        self.assertEqual(bad["n_A"], 64)
        self.assertTrue(good["ci"][0] < 0 < bad["ci"][0])
        self.assertEqual((r["cleaned"], r["repeated_readings"]), (128, 256))
        self.assertAlmostEqual(good["df"], 14)

    def test_copy_evidence_required(self):
        rows = ROWS + ROWS[:1]
        with self.assertRaises(tables.Issue):
            out(rows, duplicates="collapse_exact")
        r = out(rows, record_key=["id"], duplicates="collapse_exact")
        self.assertEqual(r["counts"], {"used": 10, "confirmed_copy": 1})
        self.assertEqual(r["decisions"][-1]["copy_of"], "row:0")

    def test_duplicate_under_default(self):
        r = out(ROWS + ROWS[:1], record_key=["id"])
        self.assertIn("duplicate_key_unresolved", r["blocks"])
        self.assertEqual(r["counts"]["duplicate_key_unresolved"], 2)
        self.assertNotIn("p", r["contrasts"][0])

    def test_distinct_ids_equal_numbers(self):
        r = out(
            ROWS + [{"id": "different", "g": "A", "y": 0}],
            record_key=["id"],
            duplicates="collapse_exact",
        )
        self.assertEqual(r["summary"]["A"]["n"], 6)

    def test_equal_rows_unknown_origin(self):
        r = out(ROWS + ROWS[:1], unit_key="row")
        self.assertIn("identical_values_kept_without_record_key", r["warnings"])
        self.assertEqual(r["summary"]["A"]["n"], 6)

    def test_disagreeing_values_quarantine_both(self):
        r = out(ROWS + [dict(ROWS[0], y=8)], record_key=["id"], duplicates="collapse_exact")
        self.assertIn("conflicting_record_key", r["blocks"])
        self.assertEqual(r["counts"]["conflicting_record_key"], 2)
        self.assertIsNone(r["summary"]["A"]["mean_ci"])

    def test_replicates_need_aggregation(self):
        r = out(ROWS + [dict(ROWS[0], y=6)])
        self.assertIn("replicate_policy_required", r["blocks"])
        self.assertEqual(r["counts"]["unresolved_replicates"], 2)
        self.assertEqual(r["contrasts"][0]["block"], "review_endpoint")

    def test_unbalanced_replicates_get_one_vote(self):
        r = out(ROWS + [dict(ROWS[0], y=9), dict(ROWS[0], y=99)], replicates="median")
        self.assertEqual(r["units"]["A"][0]["value"], 9)
        self.assertEqual(r["summary"]["A"]["mean"], 19 / 5)
        self.assertEqual(r["summary"]["A"]["n"], 5)

    def test_cross_arm_reuse(self):
        r = out(ROWS + [dict(ROWS[0], g="B")])
        self.assertIn("unit_in_multiple_independent_groups", r["blocks"])

    def test_pair_by_key_instead_of_order(self):
        ids = ["q", "p", "s", "a", "d"]
        a = [20, 40, 10, 50, 30]
        b = [15, 55, 10, 49, 24]
        paired = arm("A", a, ids) + arm("B", b, ids)[::-1]
        r = out(paired, design="paired")
        ref = stats.ttest_rel(b, a)
        got = r["contrasts"][0]
        np.testing.assert_allclose(
            [got["statistic"], got["p"], *got["ci"]],
            [ref.statistic, ref.pvalue, *ref.confidence_interval()],
        )
        self.assertEqual(r["diagnostics"]["paired_differences"]["n"], 5)
        self.assertEqual(got["n_pairs"], 5)

    def test_incomplete_pairs(self):
        r = out(
            arm("A", [1, 2, 3, 4, 5]) + arm("B", [1, 4, 2, 7], ["A3", "A2", "A0", "A1"]),
            design="paired",
        )
        self.assertAlmostEqual(r["loss_by_group"]["B"]["unit_loss"], 0.2)
        self.assertEqual(r["counts"]["unmatched_pair"], 1)
        self.assertEqual(r["summary"]["A"]["n"], 4)
        self.assertFalse(r["blocks"])

    def test_never_pair_by_row_number(self):
        with self.assertRaises(tables.Issue):
            out(ROWS, design="paired", unit_key="row")

    def test_row_exclusion(self):
        r = out(ROWS + [dict(ROWS[0], g="other")], filters={"g": ["A", "B"]})
        self.assertEqual(r["counts"]["outside_filter"], 1)
        self.assertEqual(r["row_loss"], 0)
        self.assertEqual(r["blocks"], [])

    def test_false_labels_are_groups(self):
        rows = [dict(x, g=int(x["g"] == "B")) for x in ROWS]
        self.assertEqual(out(rows, groups=["0", "1"])["summary"]["0"]["n"], 5)

    def test_unannounced_group(self):
        r = out(ROWS + arm("C", [1, 2]))
        self.assertIn("undeclared_group", r["blocks"])

    def test_unit_key_missing(self):
        r = out(ROWS + [dict(ROWS[0], id=None)])
        self.assertEqual(r["counts"]["missing_unit_key"], 1)
        self.assertIn("missingness_needs_review", r["warnings"])


class TestQuality(unittest.TestCase):
    def test_missing_not_zero(self):
        r = out(ROWS + [dict(g="A", id="A9", y="-999")], missing=["-999"])
        self.assertEqual(r["summary"]["A"]["mean"], 2)
        self.assertEqual(r["counts"]["missing_value"], 1)

    def test_zero_loss_threshold(self):
        r = out(ROWS + [dict(g="B", id="B9", y=None)], max_loss=0)
        self.assertIn("excess_loss:B", r["blocks"])
        self.assertIn("excess_loss_overall", r["blocks"])
        self.assertNotIn("p", r["contrasts"][0])

    def test_out_of_bounds_not_outlier(self):
        spec = dict(field="y", method="mean", unit="mm", bounds=[0, 100])
        r = out(ROWS + arm("A", [100, 101], ["far", "invalid"]), outcomes=[spec])
        self.assertEqual(r["summary"]["A"]["max"], 100)
        self.assertEqual(r["summary"]["A"]["outside_fences"], 1)
        self.assertEqual(r["counts"]["outside_bounds"], 1)

    def test_all_empty(self):
        r = out([dict(x, y=None) for x in ROWS])
        self.assertEqual(r["summary"]["B"]["n"], 0)
        self.assertEqual(r["decisions"][0]["reason"], "missing_value")
        self.assertEqual(r["contrasts"][0]["block"], "review_endpoint")
        ElementTree.fromstring(view.figure(r, 0.95))

    def test_unparseable(self):
        for s in ("0.1 ng", "2,3", "NaN", "Infinity", "1e230", "1e-333"):
            with self.subTest(s=s):
                r = out(ROWS + arm("A", [s], ["a9"]))
                self.assertTrue(r["blocks"])
                self.assertNotIn("p", r["contrasts"][0])

    def test_unknown_units_block(self):
        spec = dict(field="y", method="mean", unit="mg", unit_field="scale", convert={"g": 1000})
        r = out(
            [dict(row, scale="g" if i != 3 else "ug") for i, row in enumerate(ROWS)], outcomes=[spec]
        )
        self.assertEqual(r["decisions"][2]["value"], 2000.0)
        self.assertIn("unknown_unit", r["blocks"])
        self.assertNotIn("p", r["contrasts"][0])

    def test_invalid_plan(self):
        cases = [
            dict(max_loss=1),
            dict(typo=3),
            dict(unit_key=["y"]),
            dict(groups=["A", "A"]),
            dict(missing=["A"]),
            dict(outcomes=[dict(field="y", method="mean", unit="?")]),
            dict(duplicates="collapse_exact"),
            dict(seed=-1),
            dict(group="absent"),
            dict(record_key=["y"]),
            dict(design="paired", unit_key=["g", "id"]),
        ]
        for kwargs in cases:
            with self.subTest(kwargs=kwargs), self.assertRaises(tables.Issue):
                out(ROWS, **kwargs)

    def test_source_expectations(self):
        for kwargs in [dict(expected_rows=8), dict(sha256="e" * 64)]:
            with self.assertRaises(tables.Issue):
                out(ROWS, source=dict(path="observations.json", **kwargs))

    def test_filters_no_records(self):
        r = out(ROWS, filters={"g": ["X"]})
        self.assertIn("no_eligible_records", r["blocks"])
        self.assertEqual(r["counts"], {"outside_filter": 10})

    def test_insufficient_variance(self):
        r = out(arm("A", [1, 1, 1]) + arm("B", [3, 1, 3]))
        self.assertEqual(r["contrasts"][0]["block"], "constant_group")
        self.assertIsNone(r["summary"]["A"]["mean_ci"])

    def test_unmatched_large_loss(self):
        rows = arm("A", [1, 4, 5, 3, 7]) + arm("B", [7, 1], ["A1", "A4"])
        r = out(rows, design="paired")
        self.assertIn("excess_loss:B", r["blocks"])
        self.assertEqual(r["summary"]["A"]["n"], 2)

    def test_all_identical_differences(self):
        r = out(arm("A", [1, 2, 3]) + arm("B", [2, 3, 4], ["A0", "A1", "A2"]), design="paired")
        self.assertEqual(r["contrasts"][0]["block"], "constant_differences")

    def test_description_only(self):
        p = plan(group=None, groups=[], outcomes=[dict(field="y", method="describe", unit="mm")])
        r = calc.analyze(observed(ROWS), p)
        self.assertEqual(r["families"]["contrasts"], 0)
        info = r["outcomes"][0]["summary"]["all"]
        self.assertEqual(info["median"], 3.5)
        self.assertEqual(info["n"], 10)
        self.assertAlmostEqual(info["sd"], float(np.std([x["y"] for x in ROWS], ddof=1)))


class TestModels(unittest.TestCase):
    def test_welch_against_two_independent_implementations(self):
        a, b = np.array([-1.0, 4, 5, 11, 17.3]), np.array([5.0, 5, 7, 8, 9, 10, 11, 11, 15])
        r = calc.mean_test(a, b, False, 0.90)
        ref = stats.ttest_ind(b, a, equal_var=False)
        np.testing.assert_allclose(
            [r["statistic"], r["df"], r["p"], *r["ci"]],
            [ref.statistic, ref.df, ref.pvalue, *ref.confidence_interval(0.90)],
        )
        self.assertAlmostEqual(r["estimate"], b.mean() - a.mean())
        self.assertAlmostEqual(r["estimate"], -calc.mean_test(b, a, False, 0.90)["estimate"])

    def test_multigroup_reference(self):
        gs = [np.array(s, float) for s in [[0, 1, 1, 2, 4, 7], [2, 2, 3, 4, 9], [4, 7, 9, 11]]]
        r = calc.welch(gs)
        self.assertAlmostEqual(r["df1"], 2)
        if "equal_var" in __import__("inspect").signature(stats.f_oneway).parameters:
            np.testing.assert_allclose([r["statistic"], r["p"]], stats.f_oneway(*gs, equal_var=False))
        ref = stats.kruskal(*gs)
        other = calc.rank_omnibus(gs)
        self.assertAlmostEqual(other["statistic"], float(ref.statistic))

    def test_effect_size_direction(self):
        primary = out(ROWS)["contrasts"][0]
        self.assertAlmostEqual(primary["cohen_d_pooled"], 3 / (2.5**0.5))
        self.assertLess(primary["hedges_g_pooled"], primary["cohen_d_pooled"])
        self.assertGreater(primary["hedges_g_pooled"], 0)

    def test_planned_untestable_stays_in_family(self):
        family = [dict(p=0.013), dict(p=0.009), dict(block="missing"), dict(p=0.26)]
        calc.holm(family, 0.95)
        self.assertAlmostEqual(family[1]["p_holm"], 0.036)
        self.assertAlmostEqual(family[0]["p_holm"], 0.039)
        self.assertAlmostEqual(family[3]["p_holm"], 0.52)
        self.assertNotIn("p_holm", family[2])

    def test_holm_and_simultaneous_means(self):
        rows = ROWS + arm("C", [1, 7, 3, 9])
        p = plan(groups=["A", "B", "C"])
        r = calc.analyze(observed(rows), p)
        self.assertEqual(r["families"], dict(contrasts=3, omnibus=1, correlations=0))
        ep = r["outcomes"][0]
        self.assertEqual(ep["omnibus"]["test"], "Welch ANOVA")
        for pair in ep["contrasts"]:
            self.assertGreaterEqual(pair["p_holm"], pair["p"])
            self.assertLess(pair["ci_bonferroni"][0], pair["ci"][0])

    def test_bootstrap_repeats_exactly(self):
        a = np.array([2, 3, 5, 7, 11], float)
        b = np.array([1, 4, 5, 7, 7, 11], float)
        r = calc.ranks(a, b, False, 0.95, 111)
        self.assertEqual(r, calc.ranks(a, b, False, 0.95, 111))
        self.assertAlmostEqual(r["estimate"], float(np.mean(np.sign(b[:, None] - a))))
        self.assertEqual(r["method"], "exact_label_permutation")
        self.assertEqual(r["usable"], 2000)

    def test_all_ranks_separated(self):
        a, b = np.arange(5.0), np.arange(5.0, 10.0)
        r = calc.ranks(a, b, False, 0.95, 222)
        self.assertEqual(r["estimate"], 1)
        self.assertAlmostEqual(r["p"], 2 / 252)
        self.assertEqual(r["ci_warning"], "degenerate_bootstrap")
        self.assertIsNone(r["ci"])

    def test_tied_allocation(self):
        a, b = np.array([1.0, 1]), np.array([2.0, 2])
        self.assertAlmostEqual(calc.ranks(a, b, False, 0.95, 0)["p"], 2 / 6)

    def test_sign_remove_ties(self):
        r = calc.sign(np.zeros(8), np.array([0.0, 1, 1, 0, 1, 1, 1, -1]), 0.95)
        self.assertEqual((r["positive"], r["negative"], r["ties"]), (5, 1, 2))
        self.assertAlmostEqual(r["p"], 14 / 64)
        self.assertAlmostEqual(r["estimate"], 5 / 6)
        self.assertTrue(r["ci"][0] < 0.5 < r["ci"][1])

    def test_rank_omnibus(self):
        r = out(
            ROWS + arm("C", [0, 3, 4, 8]),
            groups=["A", "B", "C"],
            outcomes=[dict(field="y", method="rank", unit="score")],
        )
        self.assertEqual(r["omnibus"]["test"], "Kruskal-Wallis")
        self.assertEqual(len(r["contrasts"]), 3)

    def test_spearman_exact(self):
        a = np.array([1, 4, 3, 2, 5], float)
        r = calc.corr(a, -a, "spearman", 0.95, 5)
        self.assertAlmostEqual(r["estimate"], -1)
        self.assertAlmostEqual(r["p"], 2 / 120)
        self.assertEqual(r["p_method"], "exact_permutation")

    def test_correlation_matches_units_within_group(self):
        rows = [
            dict(x, z=v)
            for x, v in zip(ROWS, [1, 3, 5, 4, None, 500, 400, 300, 200, 100], strict=True)
        ]
        p = plan(
            outcomes=[dict(field=k, method="describe", unit="mm") for k in ["y", "z"]],
            correlations=[dict(x="y", y="z", method="pearson", group="A")],
        )
        r = calc.analyze(observed(rows), p)["correlations"][0]
        self.assertEqual(r["n"], 4)
        self.assertEqual(r["unmatched_left"], 1)
        self.assertAlmostEqual(r["estimate"], float(np.corrcoef([0, 1, 2, 3], [1, 3, 5, 4])[0, 1]))
        self.assertEqual(len(r["ci"]), 2)

    def test_disjoint_missingness(self):
        rows = [
            dict(x, z=v)
            for x, v in zip(ROWS, [1, 3, 5, 4, None, 500, 400, 300, 200, 100], strict=True)
        ]
        rows[2]["y"] = None
        p = plan(
            outcomes=[dict(field=k, method="describe", unit="mm") for k in ["y", "z"]],
            correlations=[dict(x="y", y="z", method="pearson", group="A")],
        )
        r = calc.analyze(observed(rows), p)
        self.assertEqual(r["status"], "partial")
        self.assertEqual(r["correlations"][0]["block"], "excess_joint_loss")

    def test_tiny_groups_have_no_normality_result(self):
        info = calc.summary(np.array([3.0, 9.0]), 0.95)
        self.assertEqual(info["normality"], {"unavailable": "fewer_than_three"})
        self.assertEqual(info["q1"], 4.5)

    def test_practical_decision(self):
        spec = dict(field="y", method="mean", unit="mm", important=0.01)
        self.assertEqual(out(ROWS, outcomes=[spec])["contrasts"][0]["practical"], "above_margin")
        spec["important"] = 3
        self.assertEqual(out(ROWS, outcomes=[spec])["contrasts"][0]["practical"], "unresolved")


class TestSourcesAndDelivery(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)

    def write(self, tag, text):
        f = self.base / tag
        f.write_text(text, encoding="utf-8")
        return f

    def test_sqlite_named_table(self):
        path = self.base / "a % b.sqlite"
        db = sqlite3.connect(path)
        with db:
            db.execute('CREATE TABLE "group" ("id" text primary key, g text, y real)')
            db.executemany('INSERT INTO "group" VALUES (:id,:g,:y)', ROWS[::-1])
            db.execute('CREATE VIEW v AS SELECT * FROM "group"')
        db.close()
        self.assertEqual(tables.inspect(path)["tables"], ["group"])
        original = tables.hashfile(path)
        p = self.write("p.json", json.dumps(plan(source=dict(path=path.name, table="group"))))
        data, files = units.build(p)
        self.assertEqual(original, tables.hashfile(path))
        self.assertEqual(data["source"]["meta"]["declared"]["y"].lower(), "real")
        self.assertIn(b'ORDER BY "id"', files["query.sql"])
        self.assertEqual(json.loads(files["raw.json"])["rows"][0]["at"], 'group:["A0"]')
        self.assertAlmostEqual(data["outcomes"][0]["contrasts"][0]["estimate"], 3)
        with self.assertRaises(tables.Issue):
            tables.snapshot(path, table="v")

    def test_sqlite_fallback_rowid(self):
        path = self.base / "tiny.db"
        db = sqlite3.connect(path)
        db.execute('CREATE TABLE examples ("rowid" text, value real)')
        db.execute("INSERT INTO examples VALUES ('external',1.5)")
        db.commit()
        db.close()
        data = tables.snapshot(path, table="examples")
        self.assertEqual(data["rows"][0]["at"], "examples:[1]")
        self.assertEqual(data["meta"]["order"], ["_rowid_"])

    def test_missing_database_never_created(self):
        path = self.base / "missing.sqlite3"
        with self.assertRaises(tables.Issue):
            tables.inspect(path)
        self.assertFalse(path.exists())

    def test_invalid_sqlite_file(self):
        path = self.write("bad.db", "NOT SQLITE")
        with self.assertRaises(sqlite3.DatabaseError):
            tables.inspect(path)

    def test_sqlite_journal_refused(self):
        path = self.write("test.db", "")
        self.write("test.db-wal", "")
        with self.assertRaisesRegex(tables.Issue, "journal"):
            tables.inspect(path)

    def test_json_duplicate_keys(self):
        path = self.write("bad.json", '[{"x":1,"x":2}]')
        with self.assertRaisesRegex(tables.Issue, "Duplicate"):
            tables.snapshot(path)

    def test_ragged_or_ambiguous(self):
        for body in ["x,y\n3\n", "ID,id \n1,2\n", "x,\n3,0\n", "x\n"]:
            with self.subTest(body=body), self.assertRaises(tables.Issue):
                tables.snapshot(self.write("sample.csv", body))

    def test_logical_record_numbers(self):
        raw = '\ufeffkey\ttag\n1\t"x\ny"\n2\tc\n'
        for ending in ("\n", "\r\n"):
            f = self.base / "sample.tsv"
            f.write_bytes(raw.replace("\n", ending).encode("utf8"))
            src = tables.snapshot(f)
            self.assertEqual(src["rows"][0]["cells"]["tag"], "x" + ending + "y")
            self.assertEqual(src["rows"][1]["at"], "record:3")

    def test_xlsx(self):
        try:
            import openpyxl
        except ImportError:
            self.skipTest("Optional xlsx reader")
        from datetime import datetime

        book = openpyxl.Workbook()
        sheet = book.active
        sheet.title = "Readings"
        sheet.append(["id", "sampled"])
        sheet.append(["a1", datetime(2026, 1, 2, 12)])
        p = self.base / "test.xlsx"
        book.save(p)
        self.assertEqual(tables.inspect(p)["sheets"], ["Readings"])
        self.assertEqual(
            tables.snapshot(p, sheet="Readings")["rows"][0]["cells"]["sampled"], "2026-01-02T12:00:00"
        )
        sheet.append(["a2", "=1+1"])
        book.save(p)
        book.close()
        with self.assertRaisesRegex(tables.Issue, "Formula"):
            tables.snapshot(p)

    def test_guard_spreadsheet_cells(self):
        data = tables.table_bytes(["header"], [["=3+3"], ["   +1"], ["-2"], [-2], ["@name"]])
        rows = list(csv.reader(data.decode("utf-8-sig").splitlines()))
        self.assertEqual(rows[1:], [["'=3+3"], ["'   +1"], ["'-2"], ["-2"], ["'@name"]])

    def test_roundtrip_snapshot(self):
        strange = '<i>Untrusted & "label"</i>'
        p = plan(case_id=strange)
        p["outcomes"][0]["label"] = strange
        self.write("observations.json", json.dumps(ROWS))
        path = self.write("plan.json", json.dumps(p))
        data, files = units.build(path)
        self.assertNotIn(strange, files["report.html"].decode("utf8"))
        self.assertIn("&lt;i&gt;", files["report.html"].decode("utf8"))
        self.assertEqual(json.loads(files["analysis.json"])["case_id"], strange)
        self.assertEqual(len(json.loads(files["raw.json"])["rows"]), 10)
        root = ElementTree.fromstring(files["figure-01.svg"])
        self.assertEqual(len(root.findall(".//{*}circle")), 10)

    def test_fail_closed_on_changed_original(self):
        path = self.write("plan.json", json.dumps(plan()))
        target = self.base / "run"
        self.write("observations.json", json.dumps(ROWS))
        units.run(["run", str(path), str(target)])
        self.write("observations.json", json.dumps(ROWS + [dict(g="B", id="new", y=5)]))
        with self.assertRaisesRegex(tables.Issue, "mismatch"):
            units.run(["verify", str(path), str(target)])

    def test_verify_rejects_edited_table(self):
        folder = self.base / "out"
        units.run(["demo", str(folder)])
        args = ["verify", str(units.DEMO), str(folder)]
        self.assertTrue(units.run(args)["replay_verified"])
        (folder / "clean.csv").write_text("changed", encoding="utf8")
        with self.assertRaisesRegex(tables.Issue, "clean.csv"):
            units.run(args)

    def test_preserve_existing_folder(self):
        folder = self.base / "exists"
        folder.mkdir()
        keep = folder / "report.html"
        keep.write_text("never overwrite", encoding="utf8")
        with self.assertRaises(tables.Issue):
            units.run(["demo", str(folder)])
        self.assertEqual(keep.read_text("utf8"), "never overwrite")


class TestExportLocators(unittest.TestCase):
    def rows(self):
        return [dict(v, line=i + 1) for i, v in enumerate(ROWS + ROWS[:1])]

    def trial(self, rows, loc="line", basis="Per-export row number generated after measurement"):
        return out(
            rows,
            record_key=["id"],
            duplicates="collapse_exact",
            export_locator=dict(field=loc, basis=basis),
        )

    def test_default_compares_full_record(self):
        r = out(self.rows(), record_key=["id"], duplicates="collapse_exact")
        self.assertIn("conflicting_record_key", r["blocks"])

    def test_documented_line_number(self):
        r = self.trial(self.rows())
        self.assertEqual(r["counts"], {"used": 10, "confirmed_copy": 1})
        self.assertEqual(r["decisions"][-1]["copy_of"], "row:0")
        self.assertIn("export_locator_not_compared:line", r["warnings"])

    def test_measurement_change_is_conflict(self):
        rows = self.rows()
        rows[-1]["y"] = 8
        r = self.trial(rows)
        self.assertIn("conflicting_record_key", r["blocks"])

    def test_unselected_field_still_matters(self):
        rows = [dict(v, site="T1") for v in self.rows()]
        rows[-1]["site"] = "T2"
        self.assertIn("conflicting_record_key", self.trial(rows)["blocks"])

    def test_cannot_ignore_analysis_columns(self):
        for col in ("y", "g", "id", "unknown"):
            with self.subTest(col=col), self.assertRaises(tables.Issue):
                self.trial(self.rows(), col)

    def test_unique_nonmissing_required(self):
        for repeated in (1, None, ""):
            rows = self.rows()
            rows[-1]["line"] = repeated
            with self.subTest(repeated=repeated), self.assertRaises(tables.Issue):
                self.trial(rows)

    def test_explicit_reason_required(self):
        with self.assertRaises(tables.Issue):
            self.trial(self.rows(), basis="")

    def test_paired_sqlite_workflow(self):
        """End-to-end probe with a unique export row number and a duplicated business observation."""
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d)
            source = folder / "test.db"
            db = sqlite3.connect(source)
            db.execute(
                "CREATE TABLE readings(line INTEGER PRIMARY KEY, item TEXT, setting TEXT,"
                " trial INT, signal TEXT, scale TEXT)"
            )
            rows = []
            for i, delta in enumerate([3, 2, -1, 4, 2, 5, 7, 0, -4, 3]):
                for setting, value in [("old", 10 + i), ("new", 10 + i + delta)]:
                    rows.append((str(i), setting, 1, str(value - 1), "Pa"))
                    rows.append((str(i), setting, 2, str((value + 1) / 1000), "kPa"))
            db.executemany(
                "INSERT INTO readings(item,setting,trial,signal,scale) VALUES(?,?,?,?,?)",
                [rows[0]] + rows[::-1],
            )
            db.commit()
            db.close()
            spec = dict(
                field="signal",
                unit="Pa",
                unit_field="scale",
                convert={"kPa": 1000},
                method="mean",
                important=1,
            )
            p = plan(
                source=dict(path="test.db", table="readings", expected_rows=41),
                design="paired",
                unit_key=["item"],
                basis="Independently prepared items",
                group="setting",
                groups=["old", "new"],
                record_key=["item", "setting", "trial"],
                duplicates="collapse_exact",
                replicates="mean",
                outcomes=[spec],
                export_locator=dict(field="line", basis="Assigned on export"),
            )
            path = folder / "p.json"
            path.write_text(json.dumps(p), encoding="utf8")
            data, files = units.build(path)
            obs = data["outcomes"][0]
            self.assertEqual(obs["counts"], {"used": 40, "confirmed_copy": 1})
            self.assertEqual(obs["decisions"][-1]["copy_of"], "readings:[1]")
            r = obs["contrasts"][0]
            self.assertEqual(r["n_pairs"], 10)
            self.assertAlmostEqual(r["estimate"], 2.1)
            self.assertEqual(r["df"], 9)
            self.assertEqual(len(json.loads(files["raw.json"])["rows"]), 41)
            self.assertEqual(json.loads(files["raw.json"])["rows"][-1]["cells"]["line"], 41)
