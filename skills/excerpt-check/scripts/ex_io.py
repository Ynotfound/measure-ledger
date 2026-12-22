"""Strict local text readers. CSV record number and file line are kept separately."""
from __future__ import annotations

import csv
import hashlib
import io
import json
from pathlib import Path, PureWindowsPath

from ex_values import token

MAX_BYTES = 16 * 1024 * 1024
MAX_ROWS = 50_000
MAX_FIELDS = 512


def require(ok, message):
    if not ok:
        raise ValueError(message)


def text(x, name="field"):
    require(isinstance(x, str) and bool(x.strip()), f"need nonempty text for {name}")
    return x


def unique(pairs):
    result = {}
    for k, v in pairs:
        require(k not in result, f"duplicate JSON key {k!r}")
        result[k] = v
    return result


def invalid_constant(x):
    raise ValueError("non-finite JSON constant " + x)


class JsonNumber(str):
    """Keep the literal digits and distinguish a JSON number from quoted text."""


def loads(s, *, cells=False):
    options = {"parse_float": JsonNumber, "parse_int": JsonNumber} if cells else {}
    return json.loads(s, object_pairs_hook=unique, parse_constant=invalid_constant, **options)


def shape(obj, required, extra=()):
    require(type(obj) is dict, "expected object")
    missing, surplus = set(required) - obj.keys(), obj.keys() - set(required) - set(extra)
    require(not missing and not surplus,
            f"check keys, missing {sorted(missing)}, unrecognized {sorted(surplus)}")


def read_bytes(path: Path):
    require(path.is_file() and path.stat().st_size <= MAX_BYTES,
            f"file unavailable or over {MAX_BYTES} bytes: {path.name}")
    raw = path.read_bytes()
    require(len(raw) <= MAX_BYTES, "file grew during read")
    return raw


def decode(raw, encoding):
    require(encoding in ("utf-8-sig", "gb18030", "utf-16"), "unsupported encoding")
    s = raw.decode(encoding, errors="strict")
    require("\x00" not in s and "\ufffd" not in s, "null or replacement character in input")
    return s


def sha(data):
    return hashlib.sha256(data).hexdigest()


class Files:
    """Resolve each plan dependency under one directory and read it just once."""

    def __init__(self, planfile):
        path = Path(planfile)
        require(not path.is_symlink(), "plan must be a regular file")
        self.base = path.resolve().parent
        self.data = {}
        self.lines = {}
        self.plan_name = path.name
        self.plan = loads(self.read(path.name))

    def read(self, name, encoding="utf-8-sig"):
        text(name, "file")
        require("\\" not in name and ":" not in name and not PureWindowsPath(name).drive
                and all(p not in ("", ".", "..") for p in name.split("/")),
                "use a relative file path without parent directories")
        if name not in self.data:
            path = self.base / name
            require(path.resolve() == path and path.is_relative_to(self.base),
                    "input must stay within the plan directory without symbolic links")
            b = read_bytes(path)
            require(len(self.data) < 512 and
                    sum(d[1]["bytes"] for d in self.data.values()) + len(b) <= 64 * 1024**2,
                    "input set too large")
            self.data[name] = (decode(b, encoding),
                               {"sha256": sha(b), "bytes": len(b), "encoding": encoding})
        require(self.data[name][1]["encoding"] == encoding, f"conflicting encodings for {name}")
        return self.data[name][0]

    def line(self, name, n):
        if name not in self.lines:
            # Only physical CR, LF and CRLF count as newlines.
            s = self.read(name)
            self.lines[name] = s.replace("\r\n", "\n").replace("\r", "\n").split("\n")
        lines = self.lines[name]
        require(type(n) is int and 1 <= n <= len(lines), "evidence line outside source")
        return lines[n - 1]

    def manifest(self):
        return {k: v[1] for k, v in self.data.items()}


def fields(keys):
    require(0 < len(keys) <= MAX_FIELDS, "expected 1 to 512 column labels")
    labels = [token(text(k, "column")) for k in keys]
    require(len(set(labels)) == len(labels), "ambiguous or duplicate column label")


def rows(name, content):
    """Yield (one-based record, physical start/end or None, row). No dropped lines."""
    suffix = Path(name).suffix.lower()
    if suffix in (".csv", ".tsv"):
        reader = csv.reader(io.StringIO(content, newline=""),
                            delimiter="," if suffix == ".csv" else "\t", strict=True)
        header = next(reader, [])
        fields(header)
        prev = reader.line_num
        for i, values in enumerate(reader, 1):
            require(len(values) == len(header), f"check column count at {name} record {i}")
            yield i, [prev + 1, reader.line_num], dict(zip(header, values, strict=True))
            prev = reader.line_num
        return
    if suffix == ".json":
        a = loads(content, cells=True)
        if isinstance(a, dict):
            shape(a, ["records"])
            a = a["records"]
        require(isinstance(a, list), "JSON needs an array or records array")
        it = ((None, x) for x in a)
    elif suffix in (".jsonl", ".ndjson"):
        it = (([j, j], loads(s, cells=True))
              for j, s in enumerate(io.StringIO(content, newline=""), 1) if s.strip())
    else:
        raise ValueError("choose CSV, TSV, JSON or JSONL")
    for i, (line, obj) in enumerate(it, 1):
        require(isinstance(obj, dict), f"need a JSON object at {name} record {i}")
        fields(obj)
        require(all(x is None or isinstance(x, str) for x in obj.values()),
                f"expected flat strings, numbers or null at {name} record {i}")
        for k, x in obj.items():
            (k + (x or "")).encode("utf-8")
            require("\x00" not in k + (x or "") and "\ufffd" not in k + (x or ""),
                    f"bad character in {name} record {i}")
        yield i, line, obj


def inspect(path, encoding):
    path = Path(path)
    b = read_bytes(path)
    cols = {}
    count = 0
    for count, _, row in rows(path.name, decode(b, encoding)):
        require(count <= MAX_ROWS, "too many observations")
        for col, x in row.items():
            d = cols.setdefault(col, {"present": 0, "blank": 0})
            d["present"] += 1
            d["blank"] += int(x is None or not x.strip())
    return {"file": path.name, "bytes": len(b), "sha256": sha(b),
            "records": count, "columns": cols}
