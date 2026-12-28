"""Generate JSON from scratch and compare each reported quote to its recorded location."""

from codecs import BOM_UTF8
import importlib
import json
from pathlib import Path
import random
import sys

REPO = Path(__file__).resolve().parent.parent
S = REPO / "skills" / "measure-ledger"
if not S.is_dir():
    S = REPO / "skill"
sys.path.insert(0, str(S / "scripts"))
jk = importlib.import_module("jsonkeys")


class Builder:
    def __init__(self, rng):
        self.rng = rng
        self.raw = bytearray(rng.choice([b"", BOM_UTF8]))
        self.line = self.column = 1
        self.expected = []
        self.groups = self.members = self.objects = 0

    def add(self, s):
        self.raw.extend(s.encode("utf-8"))
        if s in ("\r", "\n", "\r\n"):
            self.line += 1
            self.column = 1
        else:
            self.column += len(s)

    def space(self):
        self.add(self.rng.choice([" ", "  ", "", "\t", "\r\n", "\n", "\r"]))

    def generate(self, path=(), depth=0):
        choice = self.rng.random()
        if depth >= 5 or (depth and choice < .49):
            self.add(self.rng.choice(['"a\\",\\"v\\":23"', "true", "null", "-3.21e-7", '"雨"']))
            return
        obj = choice < .85
        self.objects += obj
        n = self.rng.randrange(5)
        self.add("{" if obj else "[")
        seen = {}
        for i in range(n):
            if i:
                self.add(",")
            self.space()
            part = (i, None)
            if obj:
                key = self.rng.choice(["", "abc", "名", "🚲", "1", "a/b~c", "\t", '"', "\\"])
                if seen and self.rng.random() < .48:
                    key = self.rng.choice(list(seen))
                location = {"line": self.line, "column": self.column, "byte": len(self.raw)}
                count, first = seen.get(key, (0, location))
                seen[key] = (count + 1, first)
                self.members += 1
                part = (key, count + 1)
                if count:
                    self.groups += count == 1
                    names = [str(k).replace("~", "~0").replace("/", "~1") for k, _ in path + (part,)]
                    self.expected.append({
                        "document": 1, "occurrence": count + 1, "first": first, "repeat": location,
                        "pointer": "/" + "/".join(names), "parent_occurrences": [x for _, x in path],
                    })
                token = json.dumps(key, ensure_ascii=self.rng.choice([True, False]))
                self.add(token.replace("/", r"\/") if self.rng.random() < .5 else token)
                self.space()
                self.add(":")
                self.space()
            self.generate(path + (part,), depth + 1)
        self.space()
        self.add("}" if obj else "]")


def main():
    rng = random.Random(3133721)
    groups = repeats = members = 0
    for i in range(5000):
        x = Builder(rng)
        x.generate()
        raw = bytes(x.raw)
        r = jk.audit(raw, limit=500, show_paths=True)
        assert x.expected == r["locations"], i
        assert r["duplicate_groups"] == x.groups, i
        assert (r["objects"], r["members"]) == (x.objects, x.members), i
        assert r["unlisted_repeats"] == 0
        groups += x.groups
        repeats += len(x.expected)
        members += x.members
    print("documents", 5000, "members", members, "groups", groups, "repeats", repeats)
    row = b'{"r":{"x":1,"x":1,"x":2},"x":null}\r\n'
    raw = row * 10000
    for limit in (0, 3, 500):
        result = jk.audit(raw, jsonl=True, limit=limit)
        assert result["duplicate_groups"] == result["documents"] == result["affected_documents"] == 10000
        assert result["unlisted_repeats"] == 20000 - limit
        for i, entry in enumerate(result["locations"]):
            p = i // 2 * len(row) + (12 if i % 2 == 0 else 18)
            assert entry["repeat"]["byte"] == p
            assert raw[p:p + 3] == b'"x"'
    print("JSONL", 10000, "groups", 10000, "repeats", 20000, "sample limits", [0, 3, 500])


if __name__ == "__main__":
    main()
