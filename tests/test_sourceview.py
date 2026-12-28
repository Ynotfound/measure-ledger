"""Exercise real cleaning and independent origin checks on synthetic publications."""

import csv
import io
import importlib
from pathlib import Path
import sys
import tempfile
import unittest

REPO = Path(__file__).resolve().parent.parent
S = REPO / "skills" / "measure-ledger"
if not S.is_dir():
    S = REPO / "skill"
sys.path.insert(0, str(S / "scripts"))
demo = importlib.import_module("demo_sourceview")
sv = importlib.import_module("sourceview")
encoded, parse = sv.encoded, sv.ledger.parse
InputError = sv.InputError
transcript = sv.transcript

A = S / "assets"
P = "/document/appendix/0/body"
args = demo.data()


def table(blob):
    return parse(blob)["document"]["appendix"][0]["body"]


def projected(rows, fields=None, **other):
    mapping = dict(basis="table A", rows="/a", fields=fields or {"r": "/x"}, **other)
    return sv.project({"a": rows}, {"main": mapping})


class TestNestedSource(unittest.TestCase):
    def test_decisions_and_representatives(self):
        files, report = sv.build(*args, "example")
        self.assertEqual(
            report["states"],
            dict(keep=4, duplicate=1, conflict=2, missing=2, review=2, exclude=1),
        )
        self.assertEqual(report["fields"], 96)
        trace = [parse(s) for s in files["observations.jsonl"].splitlines()]
        raw = sv.decode(args[1])
        for i, item in enumerate(trace):
            self.assertEqual(item["pointer"], P + "/" + str(i) + "/raw~1value")
            self.assertEqual(sv.fetch(raw, item["pointer"]), item["raw"])
        self.assertEqual(trace[1]["accountable_to"], trace[0]["pointer"])
        self.assertEqual(trace[0]["repair_inputs"], [trace[0]["pointer"]])
        self.assertEqual(trace[1]["impact"], "indirect")
        self.assertIsNone(trace[2]["accountable_to"])
        self.assertIsNone(trace[2]["value"])

    def test_json_matrix_and_objects_together(self):
        policy = (A / "wide.plan.json").read_bytes()
        original = {
            "bulletin": (".csv", (A / "bulletin.csv").read_bytes()),
            "supplement": (".json", (A / "supplement.json").read_bytes()),
        }
        before, _ = transcript.assemble("wide", policy, original, b"[]")
        header, *rows = list(
            csv.reader(io.StringIO(original["bulletin"][1].decode("utf-8-sig")))
        )
        extra = parse(original["supplement"][1], numbers_as_text=True)
        case = encoded({"data": {"cols": header, "matrix": rows}, "other": extra})
        specs = {
            "bulletin": dict(
                basis="Table 1",
                rows="/data/matrix",
                headers="/data/cols",
                fields={k: k for k in header},
            ),
            "supplement": dict(
                basis="Table 2", rows="/other", fields={k: sv.pointer(k) for k in extra[0]}
            ),
        }
        conf = parse(policy)
        for sheet in conf["sheets"]:
            for key in ("delimiter", "encoding"):
                sheet.pop(key, None)
        after, report = sv.build("wide", case, encoded(specs), encoded(conf), b"[]", "test")
        self.assertEqual(report["measurements"], 27)
        self.assertEqual(before["audit/clean.json"], after["audit/clean.json"])
        orig = sv.decode(case)
        for line in after["fields.jsonl"].splitlines():
            field = parse(line)
            self.assertEqual(sv.fetch(orig, field["pointer"]), field["raw"])
            if field["cell"].startswith("/bulletin/"):
                self.assertEqual(sv.fetch(orig, field["header"]), sv.tokens(field["cell"])[-1])

    def test_literal_numbers_and_types(self):
        doc = sv.decode(
            b'[{"x":-0},{"x":1.0000000000000000000001},{"x":1.20e+03},'
            b'{"x":"0007"},{"x":null},{"x":""},{}]'
        )
        sources, summaries, fields = projected(doc, absent_as_null=["r"])
        self.assertEqual(
            [v["r"] for v in parse(sources["main"][1])],
            ["-0", "1.0000000000000000000001", "1.20e+03", "0007", None, "", None],
        )
        self.assertEqual(
            summaries["main"]["types"]["r"], dict(number=3, text=2, null=1, absent=1)
        )
        self.assertNotIn("action", fields["/main/4/r"])
        self.assertEqual(fields["/main/6/r"]["action"], "mapped_to_null_by_rule")

    def test_no_implicit_imputation(self):
        for data in (
            [],
            [{}],
            [{"x": "1"}, {}],
            [{"x": False}],
            [{"x": []}],
            [{"x": {}}],
            [{"x": "\x00"}],
            [None],
            [[]],
            ["x"],
        ):
            with self.subTest(data=data), self.assertRaises(InputError):
                projected(data)
        with self.assertRaises(InputError):
            projected([{}], absent_as_null=["r"])
        with self.assertRaises(InputError):
            projected([{"x": "1"}], absent_as_null=["unknown"])
        for record in ({}, {"v": None}, {"v": []}, {"v": "bad"}):
            with self.assertRaises(InputError):
                projected([{"v": {"0": "ok"}}, record], {"x": "/v/0"}, absent_as_null=["x"])

    def test_paths_are_exact(self):
        for path in ("x", "/~", "/bad~2", "/d/01", "/d/-1", "/d/1", "/d/0/q", 5):
            with self.subTest(path=path), self.assertRaises(InputError):
                projected([{"d": ["ok"]}], {"x": path})
        x, s, refs = projected([{"a/b~": {"": "12"}, "unused": "y"}], {"r/~": "/a~1b~0/"})
        self.assertEqual(x["main"][1], encoded([{"r/~": "12"}]))
        self.assertEqual(s["main"]["unmapped_top_level"], {"unused": 1})
        self.assertEqual(refs["/main/0/r~1~0"]["pointer"], "/a/0/a~1b~0/")

    def test_matrix_not_ragged_or_positional(self):
        m = {
            "main": dict(
                basis="published matrix",
                headers="/cols",
                rows="/arr",
                fields={"n": "A", "u": "B"},
            )
        }
        doc = dict(cols=["B", "C", "A"], arr=[["MW", "note", "0.2"]])
        sources, s, origins = sv.project(doc, m)
        self.assertEqual(parse(sources["main"][1]), [{"n": "0.2", "u": "MW"}])
        self.assertEqual(origins["/main/0/n"]["header"], "/cols/2")
        self.assertEqual(s["main"]["unmapped_top_level"], {"C": 1})
        for invalid in (
            ["B", "B", "A"],
            ["A", "B"],
            ["A", None, "B"],
            ["A", "B", " "],
            ["a", "b", "c"],
            ["A", "B", "C", "D"],
        ):
            with self.subTest(headers=invalid), self.assertRaises(InputError):
                sv.project(dict(doc, cols=invalid), m)

    def test_mapping_rejected(self):
        spec = dict(basis="table", rows="/r", fields={"A": "/x"})
        src = {"r": [{"x": "1"}]}
        for bad in [
            dict(spec, basis=""),
            dict(spec, rows="/z"),
            dict(spec, extra=True),
            dict(spec, fields={"a": "/x", "b": "/x"}),
            dict(spec, fields={}),
            dict(spec, absent_as_null=["A", "A"]),
        ]:
            with self.assertRaises(InputError):
                sv.project(src, {"main": bad})
        for m in ({"x": spec, "y": spec}, {"../../": spec}, {}):
            with self.assertRaises(InputError):
                sv.project(src, m)
        for broken in (b'{"v":1,"v":1}', b'{"v":Infinity}', b"[NaN]"):
            with self.assertRaises(InputError):
                sv.decode(broken)

    def test_scan_all_objects_without_values(self):
        shape = sv.layout(b'[{"a":"private-example"},{},{"a":null,"b":55},[1,2]]', "")
        self.assertNotIn("private-example", str(shape))
        self.assertEqual(shape["fields"]["/a"], {"text": 1, "absent": 2, "null": 1})
        self.assertEqual(shape["fields"]["/b"], {"number": 1, "absent": 3})
        self.assertEqual(shape["widths"], {2: 1})

    def test_independent_anchor_and_replay(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "release"
            self.assertEqual(sv.run(path, *args), sv.check(path, *args))
            with self.assertRaises(InputError):
                sv.run(path, *args)
            # Even a change outside the selected table changes the source version.
            edited = encoded(dict(parse(args[1]), caption="Revised"))
            with self.assertRaises(InputError):
                sv.check(path, args[0], edited, *args[2:])
            for name in (
                "fields.jsonl",
                "sources.json",
                "observations.jsonl",
                "audit/clean.json",
                "cells.json",
                "inputs/001.json",
                "bindings.json",
            ):
                f = path / name
                saved = f.read_bytes()
                f.write_bytes(saved + b" ")
                with self.subTest(name=name), self.assertRaises(InputError):
                    sv.check(path, *args)
                f.write_bytes(saved)
            (path / "foreign").write_text("x")
            with self.assertRaises(InputError):
                sv.check(path, *args)

    def test_failure_no_output(self):
        with tempfile.TemporaryDirectory() as d:
            bad = Path(d) / "bad"
            with self.assertRaises(InputError):
                sv.run(bad, args[0], b"{}", *args[2:])
            self.assertFalse(bad.exists())


if __name__ == "__main__":
    unittest.main()
