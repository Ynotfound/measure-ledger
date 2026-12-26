"""Independent fixtures for original-table evidence and cross-file failure modes."""
from __future__ import annotations

import csv
import io
import json
import os
from pathlib import Path
import random
import shutil
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1] / "skills" / "excerpt-check"
sys.path.insert(0, str(ROOT / "scripts"))

from ex_audit import audit
from ex_page import render
from excerpts import build, check


class TableChecks(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.assets = Path(scratch.name).resolve() / "assets"
        shutil.copytree(ROOT / "assets", self.assets)
        self.path = self.assets / "table-plan.json"
        self.index = self.assets / "table-index.json"
        self.raw = self.assets / "coating-source.csv"
        self.obj = json.loads(self.index.read_bytes())
        self.spec = self.obj["tables"][0]
        self.plan = json.loads(self.path.read_bytes())
        self.measure = self.spec["measures"][0]

    def put(self):
        self.path.write_text(json.dumps(self.plan), encoding="utf8")
        self.index.write_text(json.dumps(self.obj), encoding="utf8")

    def result(self):
        self.put()
        return audit(self.path)

    def change(self, *pairs):
        data = self.raw.read_text(encoding="utf8")
        for old, new in pairs:
            self.assertIn(old, data)
            data = data.replace(old, new)
        self.raw.write_text(data, encoding="utf8")

    def invalid(self, message):
        with self.assertRaisesRegex(ValueError, message):
            self.result()

    def test_decision_sets(self):
        r = self.result()
        self.assertEqual([x["id"] for x in r["measurements"]],
                         "C02 C05 C06 C07 C08 C10 C11 C14 C15 C16 C18 C20 C22".split())
        self.assertEqual({x["id"]: x["representative"] for x in r["changes"]
                          if x["status"] == "copy"}, {"C03": "C02", "C26": "C22", "C27": "C18"})
        self.assertEqual([x["id"] for x in r["review"]],
                         "C01 C04 C09 C12 C13 C17 C19 C21 C23 C24 C25 C28 C29".split())
        self.assertEqual([x["ref"] for x in r["changes"]], [f"R{i:05d}" for i in range(1, 30)])
        self.assertEqual(r["report"]["unused_anchors"], ["S00016"])
        self.assertEqual(r["report"]["source_tables"], [
            {"file": self.raw.name, "rows": 6, "cells": 18, "errors": 4, "unmapped": ["Comment"]}])

    def test_literal_source(self):
        anchor = self.result()["anchors"]["S00002"]
        self.assertEqual([anchor["lines"], anchor["header_lines"], anchor["column_number"]],
                         [[2, 2], [1, 1], 6])
        self.assertEqual(anchor["header_unit"], "mW/cm²")
        self.assertEqual(anchor["excerpt"], "46,0041")
        self.assertEqual(anchor["conversion"]["result"]["exact"], {"value": "460041/1000"})
        self.assertEqual(anchor["context"]["panel"], "A-01")
        self.assertEqual(anchor["identity"]["panel"], "A")
        self.assertEqual(anchor["identity"]["place"], "p6/T2/A1")

    def test_rounded_collision(self):
        r = self.result()
        by_id = {x["mapped"]["id"]: x["source"] for x in r["ledger"]}
        self.assertEqual([k for k, v in by_id.items() if v.get("rounding_collision")], ["C04"])
        self.assertEqual(by_id["C04"]["status"], "mismatch")
        self.assertIn("舍入后相同，精确值不同", render(r))

    def test_source_is_independent(self):
        self.change(("46,0041", "46,0042"))
        r = self.result()
        self.assertEqual(r["ledger"][3]["status"], "keep")
        self.assertEqual(r["ledger"][4]["status"], "review")
        self.assertEqual(r["ledger"][7]["status"], "keep")
        self.assertEqual(r["ledger"][8]["issues"], ["E02.context_mismatch"])

    def test_preserve_measurement_types(self):
        m = {x["id"]: x["reading"] for x in self.result()["measurements"]}
        self.assertEqual(m["C11"]["exact"], {"value": "20", "delta": "1/4"})
        self.assertEqual((m["C14"]["kind"], m["C14"]["exact"]), ("<", {"bound": "5"}))
        self.assertEqual(m["C16"]["exact"], {"low": "17/2", "high": "11"})
        self.assertEqual(m["C18"]["exact"], {"value": "1200"})

    def test_errors_and_unlinked(self):
        r = self.result()
        self.assertEqual([x["issues"][0] for x in r["review"] if x["id"] >= "C19"],
                         ["E01.missing_cell", "E01.unreadable_value", "E01.source_outside_limits",
                          "E01.unknown_source_unit", "E01.no_anchor", "F02.missing.value",
                          "U01.unknown_unit"])
        self.assertEqual(r["anchors"]["S00014"]["lines"], [6, 7])
        self.assertEqual(r["anchors"]["S00016"]["lines"], [8, 8])
        self.assertIn("未引用的原始记录", render(r))

    def test_unmatched_locator_policy(self):
        self.plan["evidence"]["policy"] = "if_present"
        r = self.result()
        self.assertEqual(r["ledger"][24]["source"]["status"], "locator_only")
        self.assertEqual(r["ledger"][24]["status"], "keep")
        self.assertEqual(r["ledger"][18]["status"], "review")
        self.assertEqual(r["ledger"][8]["status"], "review")
        self.assertEqual(r["report"]["status"], "partial")

    def test_heavily_quoted_text(self):
        self.change(("9,4*", "<script>&"))
        r = self.result()
        self.assertEqual(r["anchors"]["S00014"]["excerpt"], "<script>&")
        html = render(r)
        self.assertIn("&lt;script&gt;&amp;", html)
        self.assertNotIn("<script>", html)

    def test_both_units_agree(self):
        self.change(("Emissivity,Scale", "Emissivity (%),Scale"))
        self.spec["measures"][2]["column"] = "Emissivity (%)"
        r = self.result()
        self.assertEqual(r["ledger"][5]["status"], "keep")
        self.assertEqual(r["ledger"][9]["issues"], ["E01.unit_disagreement"])
        self.assertEqual(r["ledger"][23]["issues"], ["E01.unknown_source_unit"])

    def test_no_inherited_unit(self):
        self.change(("0,924\",1,repeat", "0,924\",,repeat"))
        self.assertEqual(self.result()["ledger"][9]["issues"], ["E01.unknown_source_unit"])

    def test_changed_header(self):
        self.change(("Surface (K)", "Surface (°C)"))
        self.invalid("missing original columns")

    def test_ambiguous_header(self):
        self.measure["column"] = "Surface (K) [°C]"
        self.invalid("ambiguous unit")

    def test_no_unit_location(self):
        del self.spec["measures"][2]["unit_column"]
        self.invalid("unit_column")

    def test_duplicate_source_key(self):
        self.change(("in shade,2,", "in shade,1,"))
        self.invalid("duplicate anchor")

    def test_missing_context(self):
        self.change(("in shade,2,", "in shade,—,"))
        self.invalid("missing run")

    def test_column_reuse(self):
        self.measure["unit_column"] = "Panel"
        self.invalid("reuse")

    def test_duplicate_metric(self):
        self.spec["measures"][1]["metric"] = "temperature"
        self.invalid("duplicate column or metric")

    def test_duplicate_table(self):
        self.obj["tables"].append(self.spec)
        self.invalid("independent")

    def test_extraction_as_source(self):
        self.spec["file"] = self.plan["sources"][0]["file"]
        self.invalid("independent")

    def test_hard_link(self):
        try:
            os.link(self.assets / self.plan["sources"][0]["file"], self.assets / "linked.csv")
        except OSError:
            self.skipTest("hard links unavailable")
        self.spec["file"] = "linked.csv"
        self.invalid("independent")

    def test_path_traversal(self):
        self.spec["file"] = "../coating-source.csv"
        self.invalid("relative file path")

    def test_unsupported_version(self):
        self.obj["version"] = True
        self.invalid("evidence version")

    def test_cell_limit(self):
        with patch("ex_tables.MAX_ROWS", 17):
            self.invalid("too many source anchors")

    def test_empty(self):
        self.raw.write_text(self.raw.read_text("utf8").splitlines()[0] + "\n", encoding="utf8")
        self.invalid("empty original table")

    def test_mixed_text_and_tables(self):
        self.obj["anchors"] = json.loads((self.assets / "anchors.json").read_bytes())
        self.plan["sources"] += json.loads((self.assets / "plan.json").read_bytes())["sources"]
        r = self.result()
        self.assertEqual(r["report"]["rows"], 48)
        self.assertEqual(len(r["anchors"]), 25)
        self.assertEqual(r["report"]["source_backed"], 19)

    def test_non_utf8_tsv(self):
        dest = io.StringIO(newline="")
        records = csv.reader(io.StringIO(self.raw.read_text("utf8"), newline=""))
        csv.writer(dest, delimiter="\t").writerows(records)
        self.spec.update(file="table.tsv", encoding="utf-16")
        (self.assets / self.spec["file"]).write_bytes(dest.getvalue().encode("utf-16"))
        r = self.result()
        self.assertEqual(r["report"]["source_backed"], 13)
        self.assertEqual(r["anchors"]["S00014"]["lines"], [6, 7])

    def test_replay_and_change(self):
        dest = self.assets / "trial"
        self.put()
        report = build(self.path, dest)
        self.assertEqual(check(self.path, dest), report)
        self.change(("steady", "annotation"))
        with self.assertRaisesRegex(ValueError, "outputs differ"):
            check(self.path, dest)

    def exported(self):
        from handoff import mapped_rows
        result = self.result()
        mapping = json.loads((self.assets / "table-handoff.json").read_bytes())
        rows = list(mapped_rows(result, mapping).values())
        doc = {"case_id": self.plan["case_id"], "data": {"rows": rows},
               "status": result["report"]["status"], "sources": list(result["report"]["inputs"])}
        return result, doc, mapping

    def test_passage_citations_and_json_locators(self):
        from handoff import mapped_rows
        result = audit(self.assets / "plan.json")
        mapping = {"path": ["rows"], "scope": "all", "mode": "exact",
                   "columns": {k: k for k in ("id", "unit", "kind", "value", "delta", "bound",
                                               "low", "high", "status", "citation")}}
        rows = mapped_rows(result, mapping)
        q = rows["E06"]["citation"]["original"]
        line = (self.assets / q["file"]).read_text("utf8").splitlines()[int(q["line"]) - 1]
        a, b = map(int, q["span"])
        self.assertEqual(line[a:b], "−4.0 °C")
        self.assertEqual(rows["E19"]["citation"]["file"], "second.json")
        self.assertNotIn("lines", rows["E19"]["citation"])

    def test_incomplete_delivery_path(self):
        from handoff import reconcile
        result, doc, mapping = self.exported()
        mapping["path"] = ["data", "nonexistent"]
        with self.assertRaisesRegex(ValueError, "array path not found"):
            reconcile(result, doc, mapping)

    def test_wrong_decimal_marker_in_delivery(self):
        from handoff import reconcile
        result, doc, mapping = self.exported()
        doc["data"]["rows"][4]["estimate"] = "460,041"
        with self.assertRaisesRegex(ValueError, "field value"):
            reconcile(result, doc, mapping)

    def test_export_review_has_no_statistics(self):
        from handoff import reconcile
        audit_result, doc, mapping = self.exported()
        self.assertEqual(reconcile(audit_result, doc, mapping), 29)
        for row in doc["data"]["rows"]:
            if row["decision"] != "keep":
                for f in ("target_unit", "type", "estimate", "spread", "lower", "upper", "threshold"):
                    self.assertIsNone(row[f])
        self.assertEqual(doc["data"]["rows"][10]["spread"], "1/4")

    def test_export_cross_check(self):
        from handoff import reconcile
        result, doc, mapping = self.exported()
        for i, key, bad in [(3, "position", {}), (3, "review_codes", []), (2, "kept_id", "C07"),
                            (5, "rule_codes", []), (10, "spread", "0.45"), (8, "condition", "shade"),
                            (5, "row_ref", "R00009"), (3, "estimate", "460.0")]:
            row = doc["data"]["rows"][i]
            old = row[key]
            row[key] = bad
            with self.assertRaises(ValueError, msg=key):
                reconcile(result, doc, mapping)
            row[key] = old

    def test_export_original_citation(self):
        _, doc, _ = self.exported()
        row = doc["data"]["rows"][3]
        self.assertEqual(row["position"]["record"], "4")
        self.assertEqual(row["position"]["lines"], ["5", "5"])
        self.assertEqual(row["position"]["original"]["line"], "2")
        self.assertEqual(row["position"]["original"]["column"], "Flux [mW/cm²]")
        self.assertNotIn("excerpt", row["position"]["original"])

    def test_array_refuses_overwrite(self):
        from contextlib import redirect_stderr, redirect_stdout
        from handoff import main
        out = self.assets / "rows.json"
        command = [str(self.path), str(out), str(self.assets / "table-handoff.json"), "--export-rows"]
        with redirect_stderr(io.StringIO()), redirect_stdout(io.StringIO()):
            self.assertEqual(main(command), 0)
            self.assertEqual(len(json.loads(out.read_bytes())), 29)
            out.write_text("previous", encoding="utf8")
            self.assertEqual(main(command), 2)
            self.assertEqual(out.read_text("utf8"), "previous")

    def test_permutations_keep_identical_dispositions(self):
        def mapping():
            return {r["id"]: (r["status"], r["representative"], r["issues"])
                    for r in self.result()["changes"]}
        baseline = mapping()
        rng = random.Random(87225)
        for _ in range(5):
            for file in (self.raw, self.assets / "coating-extract.csv"):
                records = csv.reader(io.StringIO(file.read_text("utf8"), newline=""))
                fields = next(records)
                values = list(records)
                rng.shuffle(values)
                indices = list(range(len(fields)))
                rng.shuffle(indices)
                with file.open("w", encoding="utf8", newline="") as f:
                    csv.writer(f).writerows([row[i] for i in indices] for row in [fields] + values)
            self.assertEqual(mapping(), baseline)


if __name__ == "__main__":
    unittest.main()
