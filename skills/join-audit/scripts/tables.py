"""Small, local CSV / TSV / SQLite snapshots for Join Audit. Python 3.10+."""
from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import sqlite3
from pathlib import Path

MAX_ROWS, MAX_COLS = 50_000, 128
MAX_CELLS = 2_000_000
MAX_BYTES = 32 * 1024 * 1024


def require(ok, message):
    if not ok:
        raise ValueError(message)


def _unique(pairs):
    values = {}
    for k, v in pairs:
        require(k not in values, f"duplicate JSON key {k!r}")
        values[k] = v
    return values


def _bad_number(number):
    raise ValueError(f"non-finite JSON value {number}")


def read_json(path):
    return json.loads(Path(path).read_text("utf-8-sig"), object_pairs_hook=_unique,
                      parse_constant=_bad_number)


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, allow_nan=False, sort_keys=True,
                      separators=(",", ":")) + "\n"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def _cell(value):
    if value is None:
        return None
    require(not isinstance(value, bytes), "BLOB columns require a documented projection")
    if isinstance(value, float):
        require(math.isfinite(value), "non-finite SQLite value")
    text = str(value)
    require(len(text) <= 16_384 and "\x00" not in text, "unsupported cell size or NUL")
    return text


def _materialize(header, records):
    require(header and len(header) <= MAX_COLS, f"expected 1 to {MAX_COLS} columns")
    require(all(isinstance(s, str) and s.strip() and len(s) <= 256 and "\x00" not in s
                for s in header), "empty, overlong or invalid header")
    require(len(header) == len(set(header)), "duplicate column")
    rows = []
    size = 0
    for n, row in enumerate(records, 1):
        require(n <= MAX_ROWS and n * len(header) <= MAX_CELLS, "table exceeds row or cell limit")
        require(len(row) == len(header), f"wrong column count at data record {n}")
        cells = [_cell(c) for c in row]
        size += sum(len(c.encode()) for c in cells if c is not None)
        require(size <= MAX_BYTES, "table exceeds snapshot limit")
        rows.append(cells)
    return {"columns": list(header), "rows": rows}


def _open_db(file):
    require(file.is_file(), "SQLite file missing")
    for suffix in ["-wal", "-journal"]:
        sidecar = Path(str(file) + suffix)
        require(not (sidecar.exists() and sidecar.stat().st_size),
                "use a consistent, closed SQLite copy without a WAL or rollback journal")
    conn = sqlite3.connect(file.as_uri() + "?mode=ro&immutable=1", uri=True)
    try:
        conn.execute("PRAGMA query_only=ON")
        conn.execute("PRAGMA trusted_schema=OFF")
        return conn
    except BaseException:
        conn.close()
        raise


def _names(conn):
    return sorted(name for name, ddl in conn.execute(
        "SELECT name,sql FROM sqlite_schema WHERE type='table'")
        if not name.lower().startswith('sqlite_') and ddl and
        not ddl.lstrip().upper().startswith("CREATE VIRTUAL"))


def table_names(file):
    conn = _open_db(Path(file).resolve())
    try:
        return _names(conn)
    finally:
        conn.close()


def _table(file, name):
    conn = _open_db(file)
    try:
        require(name in _names(conn), "choose an ordinary table listed by inspect")
        quoted = '"' + name.replace('"', '""') + '"'
        info = list(conn.execute("PRAGMA table_xinfo(" + quoted + ")"))
        columns = [r[1] for r in info if r[6] == 0]
        require(0 < len(columns) <= MAX_COLS, "missing columns or too many SQLite columns")
        # Reproducible logical record numbers, including WITHOUT ROWID tables.
        fields = ", ".join('"' + x.replace('"', '""') + '"' for x in columns)
        order = ", ".join(str(i + 1) + " COLLATE BINARY" for i in range(len(columns)))
        # Users need a way back from a sorted snapshot to this specific database.
        # Never confuse a user column named rowid (including a hidden one) with the table key.
        occupied = {r[1].lower() for r in info}
        alias = next((v for v in ("rowid", "_rowid_", "oid") if v not in occupied), None)
        if alias:
            try:
                conn.execute(f"SELECT {alias} FROM {quoted} LIMIT 0")
            except sqlite3.OperationalError as exc:
                if "no such column" not in str(exc).lower():
                    raise
                alias = None  # WITHOUT ROWID
        primary = [r[1] for r in sorted(info, key=lambda r: r[5]) if r[5] and r[6] == 0]
        positions = [columns.index(k) for k in primary]
        if alias:
            fields += ", " + alias
            order += ", " + alias
        cursor = conn.execute(f"SELECT {fields} FROM {quoted} ORDER BY {order} LIMIT ?",
                              (MAX_ROWS + 1,))
        locations = []

        def records():
            for row in cursor:
                if alias:
                    locations.append({"rowid": str(row[-1])})
                    yield row[:-1]
                else:
                    key = [row[i] for i in positions]
                    if key and None not in key:
                        # Keep storage classes distinct for composite keys with mixed types.
                        locations.append({"primary_key": [_cell(k) for k in key],
                                          "types": [type(k).__name__ for k in key]})
                    else:
                        locations.append({"snapshot_only": True})
                    yield row

        result = _materialize(columns, records())
        result.update(rowid_alias=alias, primary_key=primary, locators=locations)
        return result
    finally:
        conn.close()


def snapshot(file, table=None):
    file = Path(file).resolve()
    before = file.stat()
    require(file.is_file(), "expected a regular file")
    if table is None:
        suffix = file.suffix.lower()
        require(suffix in {".csv", ".tsv"}, "choose a .csv / .tsv file or specify a SQLite table")
        require(before.st_size <= MAX_BYTES, "delimited file exceeds 32 MiB")
        data = file.read_bytes()
        reader = csv.reader(io.StringIO(data.decode("utf-8-sig"), newline=""),
                            delimiter="\t" if suffix == ".tsv" else ",", strict=True)
        header = next(reader, [])
        locations = []

        def records():
            last = reader.line_num
            for row in reader:
                locations.append({"lines": [last + 1, reader.line_num]})
                last = reader.line_num
                yield row

        result = _materialize(header, records())
        result.update(kind=suffix[1:], file_sha256=digest(data), locators=locations)
    else:
        result = _table(file, table)
        result.update(kind="sqlite", table=table)
    after = file.stat()
    require((before.st_size, before.st_mtime_ns) == (after.st_size, after.st_mtime_ns),
            "source changed while loading")
    result["content_sha256"] = digest(encode([result["columns"], result["rows"]]).encode())
    return result


def profile(snap):
    """No record values leave this function, even when there is only one row."""
    stats = {}
    for key, col in zip(snap["columns"], zip(*snap["rows"])):
        stats[key] = {
            "null": col.count(None), "blank": sum(x is not None and not x.strip() for x in col),
            "distinct_raw_nonnull": len(set(col) - {None})}
    if not snap["rows"]:
        stats = {k: {"null": 0, "blank": 0, "distinct_raw_nonnull": 0} for k in snap["columns"]}
    return {"kind": snap["kind"], "records": len(snap["rows"]), "fields": stats,
            "content_sha256": snap["content_sha256"]}
