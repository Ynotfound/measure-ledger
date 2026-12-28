"""Locate repeated member names before parsing an original JSON table into dictionaries."""

from __future__ import annotations

import argparse
from codecs import BOM_UTF8
import hashlib
import json
from pathlib import Path
import re
import sys


WS = re.compile(r"[ \t\n\r]*")
BREAK = re.compile(r"\r\n?|\n")
MAX_LIMIT = 500


class Invalid(ValueError):
    """Safe to print without disclosing the input text."""


def nonfinite(_):
    raise Invalid("non-finite number")


def positions(text, indices, bom):
    """Map sorted character indices to source locations in one forward pass."""
    loc = {}
    line, head, prev = 1, 0, 0
    offset = bom
    for pos in sorted(set(indices)):
        for end in BREAK.finditer(text, prev, pos):
            line += 1
            head = end.end()
        offset += len(text[prev:pos].encode("utf-8"))
        loc[pos] = {"line": line, "column": pos - head + 1, "byte": offset}
        prev = pos
    return loc


def records(text, jsonl):
    if not jsonl:
        yield 0, text
        return
    start = 0
    for m in BREAK.finditer(text):
        yield start, text[start:m.start()]
        start = m.end()
    if start < len(text) or not start:
        yield start, text[start:]


def pointer(path):
    return "".join("/" + str(name).replace("~", "~0").replace("/", "~1") for name, _ in path)


class Locator:
    """Second pass on a validated record. Only store the requested first/repeat pairs."""

    def __init__(self, rows, limit, show_paths):
        self.rows = rows
        self.limit = limit
        self.show_paths = show_paths
        self.path = []
        self.decoder = json.JSONDecoder(parse_int=str, parse_float=str, parse_constant=nonfinite)

    def record(self, source, base, number):
        self.base = base
        self.number = number
        self.text = source
        self.value(WS.match(source).end())
        if self.path:
            raise Invalid("unbalanced path")

    def value(self, pos):
        text = self.text
        opening = text[pos]
        if opening not in "{[":
            return self.decoder.raw_decode(text, pos)[1]
        obj = opening == "{"
        seen = {}
        pos = WS.match(text, pos + 1).end()
        j = 0
        while text[pos] not in "]}":
            if obj:
                key, end = self.decoder.raw_decode(text, pos)
                first, prev = seen.get(key, (pos, 0))
                seen[key] = (first, prev + 1)
                if prev:
                    row = {
                        "document": self.number,
                        "occurrence": prev + 1,
                        "first": self.base + first,
                        "repeat": self.base + pos,
                    }
                    if self.show_paths:
                        row["pointer"] = pointer(self.path + [(key, prev + 1)])
                        row["parent_occurrences"] = [occ for _, occ in self.path]
                    self.rows.append(row)
                    if len(self.rows) >= self.limit:
                        return None
                self.path.append((key, prev + 1))
                colon = WS.match(text, end).end()
                pos = WS.match(text, colon + 1).end()
            else:
                self.path.append((j, None))
                j += 1
            end = self.value(pos)
            self.path.pop()
            if end is None:
                return None
            pos = WS.match(text, end).end()
            if text[pos] == ",":
                pos = WS.match(text, pos + 1).end()
        return pos + 1


def audit(raw, *, jsonl=False, show_paths=False, limit=20):
    """Check all input, even if only a small number of locations is requested."""
    if type(limit) is not int or not 0 <= limit <= MAX_LIMIT:
        raise Invalid(f"limit must be between 0 and {MAX_LIMIT}")
    bom = len(BOM_UTF8) if raw.startswith(BOM_UTF8) else 0
    try:
        text = raw[bom:].decode("utf-8")
    except UnicodeDecodeError as exc:
        raise Invalid(f"invalid UTF-8 at byte {exc.start + bom}") from None
    objects = members = groups = repeats = 0
    docs = affected = 0

    def inspect(pairs):
        nonlocal objects, members, groups, repeats
        objects += 1
        members += len(pairs)
        counts = {}
        for name, _ in pairs:
            n = counts.get(name, 0)
            groups += n == 1
            repeats += n > 0
            counts[name] = n + 1
        # Only the counts are needed from the full syntax pass.
        return None

    validator = json.JSONDecoder(
        object_pairs_hook=inspect, parse_int=str, parse_float=str, parse_constant=nonfinite
    )
    rows = []
    scanner = Locator(rows, limit, show_paths)
    for base, source in records(text, jsonl):
        docs += 1
        before = repeats
        try:
            validator.decode(source)
        except json.JSONDecodeError as exc:
            pos = base + exc.pos
            p = positions(text, [pos], bom)[pos]
            raise Invalid(
                f"invalid JSON at line {p['line']}, column {p['column']}, byte {p['byte']}"
            ) from None
        except Invalid:
            raise Invalid(f"non-finite number in document {docs}") from None
        if repeats > before:
            affected += 1
            if len(rows) < limit:
                scanner.record(source, base, docs)
    if len(rows) != min(limit, repeats):
        raise Invalid("location count mismatch")
    lookup = positions(text, (r[k] for r in rows for k in ("first", "repeat")), bom)
    for row in rows:
        for side in ("first", "repeat"):
            row[side] = lookup[row[side]]
    return {
        "format": "jsonl" if jsonl else "json",
        "sha256": hashlib.sha256(raw).hexdigest(),
        "documents": docs,
        "affected_documents": affected,
        "objects": objects,
        "members": members,
        "duplicate_groups": groups,
        "repeated_members": repeats,
        "unlisted_repeats": repeats - len(rows),
        "paths_included": show_paths,
        "locations": rows,
    }


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("source", type=Path)
    cli.add_argument("--jsonl", action="store_true", help="One JSON value per physical line")
    cli.add_argument("--show-paths", action="store_true", help="Include member names in pointers")
    cli.add_argument("--limit", type=int, default=20, help=f"Example pairs, 0 to {MAX_LIMIT}")
    a = cli.parse_args(argv)
    try:
        report = audit(
            a.source.read_bytes(), jsonl=a.jsonl, show_paths=a.show_paths, limit=a.limit
        )
    except (Invalid, OSError, RecursionError, OverflowError) as exc:
        print("Stopped:", str(exc) if isinstance(exc, Invalid) else type(exc).__name__, file=sys.stderr)
        return 2
    # ASCII escape any opted-in field names for portability, including unpaired UTF-16 escapes.
    print(json.dumps(report, indent=2, ensure_ascii=True))
    return int(bool(report["repeated_members"]))


if __name__ == "__main__":
    raise SystemExit(main())
