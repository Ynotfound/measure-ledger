"""Observable end-to-end tests for the two CLIs and the negative controls."""

from contextlib import redirect_stdout, redirect_stderr
import importlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1] / "skills" / "measure-ledger"
sys.path.insert(0, str(ROOT / "scripts"))
contract = importlib.import_module("contract")
ledger = importlib.import_module("ledger")
demo = importlib.import_module("demo")


class ApplicationTests(unittest.TestCase):
    def setUp(self):
        wd = tempfile.TemporaryDirectory()
        self.addCleanup(wd.cleanup)
        self.tmp = Path(wd.name)
        self.out = self.tmp / "audit"
        self.src = ROOT / "assets" / "grid.csv"
        self.rules = ROOT / "assets" / "grid.rules.json"

    def write(self, name, value):
        path = self.tmp / name
        path.write_bytes(ledger.encoded(value))
        return path

    def invoke(self, cmd, *args, expected=0):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cmd.main([str(arg) for arg in args])
        self.assertEqual(code, expected, (out.getvalue(), err.getvalue()))
        if expected == 2:
            self.assertIn("Stopped", err.getvalue())
            return err.getvalue()
        return json.loads(out.getvalue())

    def test_full_replay_and_external_inputs(self):
        result = self.invoke(ledger, "run", self.src, self.rules, self.out)
        replay = self.invoke(
            ledger, "check", self.out, "--table", self.src, "--rules", self.rules
        )
        self.assertEqual(result, replay)
        self.assertEqual(result["observations"], 18)
        wrong = self.write("different.json", {})
        for flag in ("--table", "--rules"):
            self.assertIn(
                "does not match" if flag == "--table" else "do not match",
                self.invoke(ledger, "check", self.out, flag, wrong, expected=2),
            )
        self.assertIn(
            "exists", self.invoke(ledger, "run", self.src, self.rules, self.out, expected=2)
        )

    def test_missing_sources_do_not_publish(self):
        self.assertIn(
            "FileNotFoundError",
            self.invoke(ledger, "run", self.tmp / "none", self.rules, self.out, expected=2),
        )
        self.assertFalse(self.out.exists())

    def test_metadata_drift(self):
        ledger.run(self.src, self.rules, self.out)
        f = self.out / "manifest.json"
        obj = json.loads(f.read_bytes())
        obj["randomness"] = True
        f.write_bytes(ledger.encoded(obj))
        with self.assertRaisesRegex(ValueError, "manifest"):
            ledger.verify(self.out)

    def test_missing_pointer_and_encoding_damage(self):
        rules = json.loads(self.rules.read_bytes())
        sample = {
            "zone": "01",
            "quarter": "2025-Q2",
            "indicator": "load",
            "reading": "13",
            "uom": "kW",
            "flag": "P",
            "cell": "R5",
        }
        for k, v, code in [
            ("cell", "", "unusable_reference"),
            ("zone", "N\ufffd", "damaged_key"),
            ("reading", "\ufffd", "damaged_text"),
            ("uom", "W\ufffd", "unknown_unit"),
        ]:
            blob = ledger.encoded([{**sample, k: v}])
            out = ledger.artifacts(blob, ".json", ledger.encoded(rules))
            self.assertEqual(json.loads(out["clean.json"]), [])
            self.assertIn(code, json.loads(out["report.json"])["issue_events"])

    def test_contract_cli(self):
        case = self.write(
            "input.json",
            {
                "case_id": "01",
                "output_contract": {"required": ["a", "b"]},
                "data": [{"x": 1, "dimensions": {"value": "Q1", "type": "time"}}],
            },
        )
        summary = self.invoke(contract, "inspect", case)
        self.assertEqual(summary["fields_hint"], ["a", "b"])
        self.assertEqual(summary["layout"]["data"]["n"], 1)
        real = self.write("result.json", {"case_id": "01", "a": False, "b": [0]})
        self.assertTrue(self.invoke(contract, "check", case, real)["case_id_matches"])
        self.assertIn(
            "omitted",
            self.invoke(contract, "check", case, real, "--fields", "a", "b", "c", expected=2),
        )
        changed = self.write("second.json", {"case_id": 1.0, "a": False, "b": [0]})
        self.assertIn("mismatch", self.invoke(contract, "check", case, changed, expected=2))

    def test_coverage_cli_checks_multiplicities(self):
        coords = [{"table": "T", "cell": ["u", 1]}, {"table": "T", "cell": ["u", 2]}]
        a = self.write("a.json", coords)
        b = self.write("b.json", coords[::-1])
        self.assertTrue(self.invoke(contract, "coverage", a, b)["matches"])
        bad = self.write("bad.json", coords[:1] * 2)
        issues = self.invoke(contract, "coverage", a, bad, expected=1)
        self.assertFalse(issues["matches"])
        self.assertEqual(issues["absent"][0]["coordinate"], coords[1])
        for broken in [[None], [[1, None]], [[1, ""]], [{"t": []}], [True], [1.0]]:
            f = self.write("broken.json", broken)
            self.invoke(contract, "coverage", a, f, expected=2)

    def test_ambiguous_fields(self):
        for obj in [
            {},
            {"format": "JSON"},
            {"fields": "data"},
            {"required_fields": [{}]},
            {"schema": {}},
        ]:
            self.assertIsNone(contract.required_fields(obj))

    def test_demonstration(self):
        out = demo.compare()
        self.assertEqual(out["equal_groups_raw_rows"], 0)
        self.assertEqual(out["equal_groups_rounded"], 3)
        self.assertEqual(out["equal_groups_exact"], 2)
        self.assertEqual(out["conflicts_hidden_by_rounding"], [[5, 6]])
        self.assertTrue(out["changed_measurement_detected"])
        self.assertFalse(out["coordinate_swap_with_repetition"]["matches"])


if __name__ == "__main__":
    unittest.main()
