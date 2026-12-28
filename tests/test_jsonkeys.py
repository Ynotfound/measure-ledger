"""Cross-check duplicate JSON members, original offsets and privacy defaults."""
from codecs import BOM_UTF8
from contextlib import redirect_stderr, redirect_stdout
from hashlib import sha256
import importlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest

REPO = Path(__file__).resolve().parent.parent
S = REPO / "skills" / "measure-ledger"
if not S.is_dir():
    S = REPO / "skill"
sys.path.insert(0, str(S / "scripts"))
jk = importlib.import_module("jsonkeys")
sv = importlib.import_module("sourceview")


class DuplicateMembers(unittest.TestCase):
    def test_scope_and_existing_guard(self):
        data = b'[{"v":1,"v":2,"v":3},{"v":1,"unit":{"v":0}},{"v":2,"v":2}]'
        r = jk.audit(data)
        self.assertEqual((r["objects"], r["members"]), (4, 8))
        self.assertEqual((r["duplicate_groups"], r["repeated_members"]), (2, 3))
        self.assertEqual([s["occurrence"] for s in r["locations"]], [2, 3, 2])
        samples = r["locations"]
        self.assertEqual(samples[0]["first"], samples[1]["first"])
        self.assertEqual(samples[0]["repeat"]["byte"], data.index(b'"v":2'))
        with self.assertRaisesRegex(sv.InputError, "duplicate key"):
            sv.decode(data)

    def test_escaped_names_not_normalization_or_case(self):
        text = '{"A":1,"a":4,"A ":2,"\\u0041":3,"é":1,"e\\u0301":0,"🚲":5,"\\ud83d\\udeb2":8}'
        report = jk.audit(text.encode(), show_paths=True)
        self.assertEqual([q["pointer"] for q in report["locations"]], ["/A", "/🚲"])
        self.assertEqual(report["sha256"], sha256(text.encode()).hexdigest())

    def test_nested_repeated_parent_and_escaped_pointer(self):
        text = b'{"x/~":[{"":1,"":2}],"x/~":[{"":4,"":5}]}'
        a, b, c = jk.audit(text, show_paths=True)["locations"]
        self.assertEqual(a["pointer"], "/x~1~0/0/")
        self.assertEqual(b["pointer"], "/x~1~0")
        self.assertEqual(c["pointer"], a["pointer"])
        self.assertEqual(a["parent_occurrences"], [1, None])
        self.assertEqual(c["parent_occurrences"], [2, None])
        self.assertEqual(c["first"]["byte"], text.index(b'"":4'))

    def test_raw_offsets_include_bom_and_newlines(self):
        text = '{\r\n  "高度": "中", "层":3,\r"层":8,\n  "高度": 4}'
        raw = BOM_UTF8 + text.encode()
        a, b = jk.audit(raw)["locations"]
        self.assertEqual(a["first"], {"line": 2, "column": 14, "byte": raw.index('"层"'.encode())})
        self.assertEqual(a["repeat"], {"line": 3, "column": 1, "byte": raw.rindex('"层"'.encode())})
        self.assertEqual(b["first"]["column"], 3)
        self.assertEqual(b["repeat"]["line"], 4)
        self.assertEqual(b["repeat"]["byte"], raw.rindex('"高度"'.encode()))

    def test_strings_cannot_create_members(self):
        x = json.dumps({'x': '","x":"x",\r\n {"key":1,"key":3}', 'g': [False, True, None, [], {}]})
        r = jk.audit(x.encode())
        self.assertEqual((r["members"], r["repeated_members"], r["objects"]), (2, 0, 2))

    def test_number_lexemes(self):
        r = jk.audit(b'{"v":' + b'1' * 7700 + b',"v":-123.000001e+99999}')
        self.assertEqual(r["repeated_members"], 1)
        self.assertGreater(r["locations"][0]["repeat"]["byte"], 7700)

    def test_jsonl_lines_are_separate(self):
        raw = b'{"k":1}\r\n{"k":2}\n{"k":1,"k":0}\r{"k":3,"k":2}\n'
        r = jk.audit(raw, jsonl=True)
        self.assertEqual((r["documents"], r["affected_documents"]), (4, 2))
        self.assertEqual([s["document"] for s in r["locations"]], [3, 4])
        self.assertEqual(r["locations"][0]["first"]["line"], 3)
        self.assertEqual(r["locations"][1]["first"]["byte"], raw.index(b'"k":3'))
        with self.assertRaises(jk.Invalid):
            jk.audit(raw)

    def test_members_in_different_records_are_not_duplicates(self):
        r = jk.audit(b'{"a":2}\n{"a":2}\n', jsonl=True)
        self.assertEqual(r["repeated_members"], 0)
        self.assertEqual(jk.audit(b'[{"a":1},{"a":1}]')["duplicate_groups"], 0)

    def test_limits_count_all_members_and_validate_late_input(self):
        raw = b'{"a":1,"a":3,"a":5}\n{"b":1,"b":4}\n'
        for limit in (0, 1, 2, 3, 20):
            r = jk.audit(raw, jsonl=True, limit=limit)
            self.assertEqual((r["duplicate_groups"], r["repeated_members"]), (2, 3))
            self.assertEqual(len(r["locations"]), min(3, limit))
            self.assertEqual(r["unlisted_repeats"], max(0, 3 - limit))
            with self.assertRaisesRegex(jk.Invalid, "line 3"):
                jk.audit(raw + b'[] trailing', jsonl=True, limit=limit)
        for limit in [-1, True, 2.5, 501]:
            with self.assertRaises(jk.Invalid):
                jk.audit(b"[]", limit=limit)

    def test_reject_bad_input(self):
        for raw in [b'', b'  ', b'\x80', b'{"a":0,}', b'[1,NaN]', b'Infinity', b'-Infinity',
                    b'{"a":1}{"a":2}', b'{"a":5,"a":02}', b'"\x01"', BOM_UTF8 + BOM_UTF8 + b'0']:
            with self.subTest(raw=raw), self.assertRaises(jk.Invalid):
                jk.audit(raw)
        with self.assertRaisesRegex(jk.Invalid, "line 2"):
            jk.audit(b'{}\r\n\r\n{}', jsonl=True)

    def test_no_printing_content_or_mutating_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "private-name.json"
            for body, code in [(b'{"privateName":"privateValue","privateName":1}', 1),
                               (b'{"privateName":"privateValue"}', 0),
                               (b'{"privateName":"privateValue",}', 2)]:
                source.write_bytes(body)
                out, err = io.StringIO(), io.StringIO()
                with redirect_stdout(out), redirect_stderr(err):
                    status = jk.main([str(source)])
                self.assertEqual(status, code)
                combined = out.getvalue() + err.getvalue()
                self.assertNotIn("private", combined.lower())
                if code == 2:
                    self.assertFalse(out.getvalue())
                else:
                    self.assertEqual(json.loads(out.getvalue())["repeated_members"], code)
                    self.assertFalse(err.getvalue())
                self.assertEqual(source.read_bytes(), body)
                self.assertEqual(list(Path(tmp).iterdir()), [source])


if __name__ == "__main__":
    unittest.main()
