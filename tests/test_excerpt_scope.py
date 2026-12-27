"""Independent invariants and synthetic failures for Excerpt Check rule review."""
from __future__ import annotations

import contextlib
import io
import itertools
import json
from pathlib import Path
import random
import shutil
import sqlite3
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parents[1] / "skills" / "excerpt-check"
sys.path.insert(0, str(HERE / "scripts"))
from scope_check import changes, compare, encode, main, relations  # noqa: E402

A = HERE / "assets"


def write(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False) + "\n", encoding="utf8")
    return path


def direct_pairs(partition, resolved):
    pairs = set()
    for i, j in itertools.combinations(partition, 2):
        a, b = partition[i], partition[j]
        if a["group"] is None or a["group"] != b["group"]:
            continue
        if resolved and "review" in (a["status"], b["status"]):
            continue
        pairs.add((i, j))
    return pairs


class TwoPartitions(unittest.TestCase):
    def test_random_partitions_against_explicit_edges(self):
        rng = random.Random(104)
        for n in range(1, 42):
            def build():
                return {i: {"ref": f"R{i}", "group": rng.choice((None, 0, 1, 2, 3)),
                            "status": rng.choice(("copy", "review", "keep"))} for i in range(n)}
            a, b = build(), build()
            for resolved in (False, True):
                summary, by_row = relations(a, b, resolved)
                left, right = direct_pairs(a, resolved), direct_pairs(b, resolved)
                self.assertEqual(summary["unchanged"], len(left & right))
                for op, delta in (("lost", left - right), ("gained", right - left)):
                    self.assertEqual(summary[op], len(delta))
                    for i in range(n):
                        self.assertEqual(by_row[i][op], sum(i in edge for edge in delta))

    def test_large_cluster_is_counted_without_edge_list(self):
        n = 50000
        a = {i: {"group": "A"} for i in range(n)}
        b = {i: {"group": i % 2} for i in a}
        totals, moves = relations(a, b)
        self.assertEqual(totals, {"lost": 625000000, "gained": 0, "unchanged": 624975000})
        self.assertEqual(moves[21], {"lost": n // 2, "gained": 0})

    def test_key_paths_cannot_swallow_dots_or_slashes(self):
        x = {"A.B": {"C/D": 0}, "A": ["B"], "extra": None}
        y = {"A.B": {"C/D": False}, "A": ["B"], "new": None}
        d = list(changes(x, y))
        self.assertEqual([p["path"] for p in d], [["A.B", "C/D"], ["extra"], ["new"]])
        self.assertEqual([p["operation"] for p in d], ["replace", "remove", "add"])


class ScopeCheck(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.t = Path(tmp.name)
        self.first = self.t / "a.json"
        self.last = self.t / "b.json"
        self.src = self.t / "ports.csv"
        self.csv = self.t / "selected.csv"
        self.dest = self.t / "result.json"
        shutil.copyfile(A / "ports-draft.json", self.first)
        shutil.copyfile(A / "ports-current.json", self.last)
        shutil.copyfile(A / "ports.csv", self.src)
        self.config = json.loads(self.last.read_text(encoding="utf8"))

    def report(self, path=None):
        return compare(self.first, self.last, path)

    def cli(self, *extra):
        with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
            return main([str(self.first), str(self.last), str(self.dest), *map(str, extra)])

    def test_same_counts_different_evidence(self):
        r = self.report()
        self.assertEqual(r["affected"], 9)
        for k in ("before", "after"):
            self.assertEqual([r[k][f] for f in ["rows", "groups", "kept", "copies", "review"]],
                             [11, 8, 6, 2, 3])
        self.assertEqual(r["identity_pairs"], {"unchanged": 0, "gained": 3, "lost": 3})
        self.assertEqual(r["accepted_pairs"], {"unchanged": 0, "gained": 2, "lost": 2})
        self.assertEqual(r["signals"]["decision_without_local_edit"], 2)
        self.assertEqual(r["rule_edits"], [{"path": ["aliases", "side", "P2"],
                          "operation": "replace", "before": "North", "after": "South"}])
        self.assertIsNone(r["selection_check"])

    def test_copy_can_keep_status_but_change_its_reference(self):
        r = self.report()
        a = next(x for x in r["details"] if x["before"]["id"] == "A03")
        self.assertEqual([a[k]["representative"] for k in ("before", "after")], ["A01", "A02"])
        self.assertEqual(a["decisions"], ["representative"])
        self.assertEqual(a["accepted_peers"], {"lost": 1, "gained": 1})

    def test_decisions_propagate_beyond_alias(self):
        rows = self.report()["details"]
        impact = [(r["before"]["id"], r["before"]["status"], r["after"]["status"])
                  for r in rows if "decision_without_local_edit" in r["signals"]]
        self.assertEqual(impact, [("B01", "review", "keep"), ("C02", "keep", "review")])
        self.assertEqual([x["id"] for x in self.report()["expected_selection"]],
                         ["A01", "A02", "B01", "B02", "C01", "D01"])

    def test_identity_and_source_reordering(self):
        first = json.loads(self.first.read_text(encoding="utf8"))
        content = self.src.read_text(encoding="utf8").splitlines()
        self.src.write_text("\n".join(content[:6]) + "\n", encoding="utf8")
        (self.t / "more.csv").write_text("\n".join([content[0], *content[6:]]) + "\n", encoding="utf8")
        first["sources"].append({"file": "more.csv", "numbers": "point"})
        write(self.first, first)
        first["sources"].reverse()
        first["identity"].reverse()
        write(self.last, first)
        r = self.report()
        self.assertEqual(r["details"], [])
        self.assertEqual(r["accepted_pairs"]["unchanged"], 2)
        self.assertEqual(len(r["rule_edits"]), 2)

    def test_row_alias_and_changed_values_not_conflated(self):
        self.config["metrics"]["flux"]["units"]["kW/m²"]["factor"] = "1001"
        write(self.last, self.config)
        results = self.report()
        self.assertGreater(results["signals"]["retained_reading_changed"], 0)
        a = results["details"][0]
        self.assertEqual(a["after"]["reading"]["exact"]["value"], "18018/25")

    def test_unmatched_id_and_repeated_id_preserve_physical_rows(self):
        data = self.src.read_text(encoding="utf8").replace("A03,", ",").replace("C01,", "D01,")
        self.src.write_text(data, encoding="utf8")
        report = self.report()
        self.assertEqual(sum(report["transitions"].values()), 11)
        self.assertEqual(len({(r["file"], r["record"]) for r in report["details"]}), report["affected"])
        self.assertNotIn("D01", [x["id"] for x in report["expected_selection"]])

    def test_different_sources_fail_even_if_the_aggregate_is_unchanged(self):
        folder = self.t / "other"
        folder.mkdir()
        shutil.copyfile(self.last, folder / self.last.name)
        (folder / "ports.csv").write_bytes(self.src.read_bytes() + b" ")
        with self.assertRaises(ValueError):
            compare(self.first, folder / self.last.name)
        (folder / "ports.csv").write_bytes(self.src.read_bytes().replace(b"0.720", b"0.7200"))
        with self.assertRaisesRegex(ValueError, "keep input"):
            compare(self.first, folder / self.last.name)

    def test_different_case_is_not_a_rule_edit(self):
        self.config["case_id"] = "other"
        write(self.last, self.config)
        with self.assertRaisesRegex(ValueError, "different cases"):
            self.report()

    def test_export_same_size_duplicate_and_missing(self):
        d = self.report(A / "ports-query.csv")["selection_check"]
        self.assertFalse(d["ok"])
        self.assertEqual(d["records"], 6)
        self.assertEqual(d["located"], 5)
        self.assertEqual(d["errors"][0]["issues"], ["duplicate_location"])
        self.assertEqual(d["missing"], [{"file": "ports.csv", "record": 4, "id": "B01"}])

    def test_export_does_not_count_wrong_id(self):
        self.csv.write_text("file,record,id\nports.csv,1,A02\nports.csv,3,A03\n"
                            "ports.csv,8,C02\nports.csv,99,X\n", encoding="utf8")
        d = self.report(self.csv)["selection_check"]
        self.assertEqual(len(d["missing"]), 6)
        self.assertEqual([r["issues"][0] for r in d["errors"]],
                         ["id_mismatch", "excluded_copy", "excluded_review", "unknown_location"])

    def test_order_independent_export_from_independent_sql_query(self):
        with contextlib.closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE TABLE sample (rec INTEGER PRIMARY KEY, sample TEXT)")
            db.executemany("INSERT INTO sample VALUES (?,?)",
                           [(1, "A01"), (2, "A02"), (4, "B01"), (5, "B02"), (7, "C01"), (10, "D01")])
            db.execute("CREATE TABLE tag (rec INTEGER, label TEXT)")
            db.executemany("INSERT INTO tag VALUES (?,?)",
                           [(1, "x"), (2, "x"), (5, "x"), (7, "x"), (7, "y"), (10, "x")])
            self.csv = self.csv.with_suffix(".tsv")

            def query(sql):
                data = "file\trecord\tid\n"
                data += "".join(f"ports.csv\t{i}\t{k}\n" for i, k in db.execute(sql))
                self.csv.write_text(data, encoding="utf8")
                return self.report(self.csv)["selection_check"]

            bad = query("SELECT rec,sample FROM sample JOIN tag USING(rec) ORDER BY rec")
            good = query("SELECT rec,sample FROM sample ORDER BY sample DESC")
            self.assertFalse(bad["ok"])
            self.assertTrue(good["ok"])
            self.assertEqual(good["records"], bad["records"])
            self.assertEqual(good["located"], 6)

    def test_header_only_and_empty_table_are_distinguished(self):
        self.csv.write_text("file,record,id\n", encoding="utf8")
        status = self.report(self.csv)["selection_check"]
        self.assertEqual(len(status["missing"]), 6)
        self.csv.write_text("", encoding="utf8")
        with self.assertRaisesRegex(ValueError, "need file"):
            self.report(self.csv)

    def test_json_ids_are_text_and_record_is_not_float(self):
        path = self.csv.with_suffix(".json")
        for n, value in [(1, 1), (1.0, "A01"), ("01", "A01"), ("0", "A01"), (None, "A01")]:
            write(path, [{"file": "ports.csv", "record": n, "id": value}])
            with self.assertRaisesRegex(ValueError, "invalid file"):
                self.report(path)
        write(path, [{"file": "ports.csv", "record": 1, "id": "A01"}])
        self.assertEqual(self.report(path)["selection_check"]["located"], 1)

    def test_export_readback_still_detects_duplicate_if_id_first_wrong(self):
        self.csv.write_text("file,record,id\nports.csv,1,other\nports.csv,1,A01\n", encoding="utf8")
        d = self.report(self.csv)["selection_check"]
        self.assertEqual(d["located"], 1)
        self.assertEqual(d["errors"][1]["issues"], ["duplicate_location"])
        self.assertEqual(len(d["missing"]), 5)

    def test_preserves_exact_digits_and_wont_replace_existing_report(self):
        self.assertEqual(self.cli(), 0)
        raw = self.dest.read_bytes()
        self.assertEqual(encode(self.report()), raw)
        self.assertEqual(self.cli(), 2)
        self.assertEqual(self.cli("--verify"), 0)
        self.dest.write_bytes(raw.replace(b"A01", b"A09", 1))
        self.assertEqual(self.cli("--verify"), 2)
        self.assertEqual(self.cli(), 2)
        self.assertNotEqual(raw, self.dest.read_bytes())

    def test_diagnostic_status_survives_verify(self):
        args = ["--export", A / "ports-query.csv"]
        self.assertEqual(self.cli(*args), 3)
        self.assertTrue(self.dest.is_file())
        self.assertEqual(self.cli(*args, "--verify"), 3)
        self.assertEqual(self.cli("--verify"), 2)

    def test_preview_can_be_verified_and_detects_a_change(self):
        page = self.t / "index.html"
        flags = ["--export", A / "ports-query.csv", "--preview", page]
        self.assertEqual(self.cli(*flags), 3)
        self.assertEqual(self.cli(*flags, "--verify"), 3)
        html = page.read_text(encoding="utf8")
        self.assertIn("下游导出有出入", html)
        self.assertIn("位置重复", html)
        self.assertIn("B01", html)
        self.assertIn("C01", html)
        self.assertIn("A03", html)
        page.write_bytes(page.read_bytes().replace(b"A03", b"A04"))
        self.assertEqual(self.cli(*flags, "--verify"), 2)

    def test_preview_never_clobbers_an_existing_page(self):
        page = self.t / "index.html"
        page.write_bytes(b"prior")
        self.assertEqual(self.cli("--preview", page), 2)
        self.assertFalse(self.dest.exists())
        self.assertEqual(page.read_bytes(), b"prior")

    def test_preview_rejects_duplicate_or_wrong_paths(self):
        self.assertEqual(self.cli("--preview", self.t / "look.txt"), 2)
        self.dest = self.t / "same.html"
        self.assertEqual(self.cli("--preview", self.dest), 2)
        self.assertFalse(self.dest.exists())

    def test_preview_escapes_identifiers_and_configuration(self):
        from scope_page import render
        r = self.report(A / "ports-query.csv")
        attack = '</bdi><script>1</script><img src=a>'
        r["selection_check"]["missing"][0]["id"] = attack
        r["rule_edits"][0]["before"] = attack
        r["after"]["case_id"] = attack
        r["details"][0]["before"]["id"] = attack
        html = render(r).decode("utf8")
        self.assertNotIn("<script", html)
        self.assertNotIn("<img", html)
        self.assertEqual(html.count("&lt;script&gt;"), 4)
        self.assertIn("default-src 'none'", html)
        self.assertIn("form-action 'none'", html)

    def test_preview_caps_details_and_tells_when_not_checked(self):
        from scope_page import render
        r = self.report()
        r["details"] *= 20
        r["affected"] = len(r["details"])
        html = render(r).decode("utf8")
        self.assertIn("120 / 180", html)
        self.assertIn("下游导出未核对", html)
        self.assertLess(len(html), 130000)
        plain = render(compare(self.first, self.first)).decode("utf8")
        self.assertIn("未发现解读", plain)

    def test_one_condition_omission_keeps_papers_and_repeats_apart(self):
        key = self.report()["key_check"]
        self.assertFalse(key["omission_skipped"])
        self.assertEqual(key["varying_unmapped"], [])
        side, cycle = key["omit_one"]
        self.assertEqual([side[x] for x in ("field", "rows_at_risk", "pairs", "equal", "hidden", "visible")],
                         ["side", 4, 2, 1, 0, 1])
        self.assertEqual([e["id"] for e in side["examples"]["equal"]], ["A01", "A02"])
        self.assertEqual(cycle["pairs"], 0)

    def test_omission_can_hide_distinct_readings(self):
        rows = ["id,paper,place,side,cycle,metric,value,unit"]
        for i, a in enumerate(["1.01", "1.02", "1.03", "1.03", "2.01", "<1.01"]):
            rows.append(f"Z{i},demo,P1,N,{i},flux,{a},W/m²")
        self.src.write_text("\n".join(rows) + "\n", encoding="utf8")
        side, cycle = self.report()["key_check"]["omit_one"]
        self.assertEqual(side["pairs"], 0)
        self.assertEqual([cycle[x] for x in ("groups_at_risk", "rows_at_risk", "pairs", "equal", "hidden", "visible")],
                         [1, 6, 15, 1, 5, 9])
        self.assertEqual([x["id"] for x in cycle["examples"]["hidden"]], ["Z0", "Z1"])

    def test_unused_fields_expose_accepted_copies_that_need_review(self):
        lines = self.src.read_text(encoding="utf8").splitlines()
        out = [lines[0] + ",device"]
        for s in lines[1:]:
            out.append(s + (",right" if s.startswith(("A03,", "C03,")) else ",left"))
        self.src.write_text("\n".join(out) + "\n", encoding="utf8")
        notes = self.report()["key_check"]["varying_unmapped"]
        self.assertEqual([entry["representative"] for entry in notes], ["A02"])
        self.assertEqual([x["id"] for x in notes[0]["columns"]["device"]], ["A02", "A03"])

    def test_omit_one_matches_explicit_pairs_with_random_context(self):
        from scope_keys import stress
        rng = random.Random(281)
        dims = ["side", "cycle", "thermocouple"]
        fields = ["paper", "place", "metric", *dims]
        for trial in range(14):
            pool = list(itertools.product("AB", "PQ", "f", "LR", "1234", "xyz"))
            rng.shuffle(pool)
            records = {}
            truth = {}
            for i, row in enumerate(pool[:31 + trial]):
                n = rng.randrange(5)
                kind = rng.choice(["point", "point", "lt"])
                result = {"kind": kind, "exact": {"v": str(n)}, "display": {"v": str(n // 2)}}
                ident = str(i)
                truth[ident] = (row, (kind, n), (kind, n // 2))
                records[("x", i + 1)] = {
                    "file": "x", "record": i + 1, "mapped": dict(zip(fields, row)) | {"id": ident},
                    "group": ident, "status": "keep", "unmapped": [],
                    "conversion": {"target": "V", "result": result},
                }
            checks = stress(records, fields)["omit_one"]
            for dim, stat in enumerate(checks, 3):
                expected = {"equal": 0, "hidden": 0, "visible": 0}
                touched = set()
                for a, b in itertools.combinations(truth, 2):
                    left, right = truth[a], truth[b]
                    if any(x != y and k != dim for k, (x, y) in enumerate(zip(left[0], right[0]))):
                        continue
                    touched.update([a, b])
                    if left[1] == right[1]:
                        expected["equal"] += 1
                    elif left[2] == right[2]:
                        expected["hidden"] += 1
                    else:
                        expected["visible"] += 1
                self.assertEqual({k: stat[k] for k in expected}, expected)
                self.assertEqual(stat["pairs"], sum(expected.values()))
                self.assertEqual(stat["rows_at_risk"], len(touched))

    def test_large_identity_declares_skip(self):
        from scope_keys import stress
        out = stress({}, ["paper", "place", "metric", *[str(i) for i in range(33)]])
        self.assertTrue(out["omission_skipped"])
        self.assertEqual(out["omit_one"], [])

    def test_example_report_shows_independent_repeats_with_same_display(self):
        from scope_page import render
        source = A / "table-plan.json"
        r = compare(source, source)
        run = next(c for c in r["key_check"]["omit_one"] if c["field"] == "run")
        self.assertEqual([run[tag] for tag in ("equal", "hidden", "visible")], [1, 1, 1])
        html = render(r).decode()
        self.assertIn("精确值不同", html)
        for pos in run["examples"]["hidden"]:
            self.assertIn(pos["id"], html)

    def test_previously_published_examples_have_no_phantom_differences(self):
        for name in ("plan.json", "table-plan.json"):
            r = compare(A / name, A / name)
            self.assertEqual(r["affected"], 0)
            self.assertEqual(r["rule_edits"], [])
            self.assertEqual(r["accepted_pairs"]["lost"], 0)
            self.assertEqual(r["identity_pairs"]["gained"], 0)


if __name__ == "__main__":
    unittest.main()
