"""Tabular snapshots and field inspection. SQLite access is read-only and table-scoped."""

import csv
from datetime import date, datetime, time
import hashlib
import io
import json
import math
from pathlib import Path
import sqlite3


class Issue(ValueError):
    """A data or design problem that needs a human decision."""


def need(ok, text):
    if not ok:
        raise Issue(text)


def namesafe(obj, allowed, where):
    need(isinstance(obj, dict), f"{where} must be an object")
    extra = set(obj) - set(allowed.split())
    need(not extra, f"Unknown {where} fields: {sorted(extra)}")


def strict_object(items):
    result = {}
    for k, v in items:
        need(k not in result, f"Duplicate JSON key {k!r}")
        result[k] = v
    return result


def bad_number(_):
    raise Issue("Non-finite JSON constant")


def loads(text):
    return json.loads(text, object_pairs_hook=strict_object, parse_constant=bad_number)


def canonical(obj):
    return json.dumps(obj, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":"))


def sha(data):
    return hashlib.sha256(data).hexdigest()


def hashfile(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for group in iter(lambda: f.read(1048576), b""):
            h.update(group)
    return h.hexdigest()


def atom(x):
    if isinstance(x, (date, time, datetime)):
        return x.isoformat()
    if isinstance(x, float):
        need(math.isfinite(x), "Non-finite source number")
    need(x is None or isinstance(x, (str, int, float, bool)), "Expected a scalar field")
    need(not isinstance(x, str) or "\0" not in x, "NUL byte in field")
    return x


def valid_header(header):
    need(header and all(isinstance(k, str) and k.strip() for k in header), "Blank column name")
    need(len({k.strip().casefold() for k in header}) == len(header), "Ambiguous column names")
    return list(header)


def from_rows(records, locator):
    it = iter(records)
    header = valid_header(next(it, []))
    rows = []
    for i, row in enumerate(it, 2):
        need(len(row) == len(header), f"Row {i} width disagrees with the header")
        rows.append(
            dict(at=locator + str(i), cells={k: atom(v) for k, v in zip(header, row, strict=True)})
        )
    return header, rows


def ident(name):
    return '"' + name.replace('"', '""') + '"'


def database(path, table, listing=False):
    need(
        not any(Path(str(path) + end).exists() for end in ("-journal", "-wal")),
        "Use a consistent standalone SQLite snapshot without a live journal",
    )
    db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=3)
    try:
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN")
        available = {
            name: ddl
            for name, ddl in db.execute(
                "SELECT name, sql FROM sqlite_schema WHERE type='table' ORDER BY name"
            )
            if not name.startswith("sqlite_") and ddl and "VIRTUAL TABLE" not in ddl.upper()
        }
        if listing and table is None:
            return {"tables": list(available)}
        need(table in available, f"Select one physical table from {list(available)}")
        fields = list(
            db.execute("SELECT name, type, pk FROM pragma_table_info(?) ORDER BY cid", (table,))
        )
        names = valid_header([v[0] for v in fields])
        pk = [x[0] for x in sorted(fields, key=lambda v: v[2]) if x[2]]
        # An explicit PK gives a stable locator. Otherwise choose an unshadowed SQLite rowid.
        rowid = next(
            (k for k in ("rowid", "_rowid_", "oid") if k not in {s.lower() for s in names}), None
        )
        need(pk or rowid, "No addressable SQLite rowid or primary key")
        sorting = pk or [rowid]
        cols = ", ".join(map(ident, names))
        query = "SELECT " + ("" if pk else rowid + ", ") + cols + " FROM " + ident(table)
        query += " ORDER BY " + ", ".join(map(ident, sorting))
        rows = []
        for rec in db.execute(query):
            data = dict(zip(names, map(atom, rec if pk else rec[1:]), strict=True))
            values = [data[k] for k in pk] if pk else [rec[0]]
            need(None not in values, "Null primary key in SQLite source")
            rows.append(dict(at=table + ":" + canonical(values), cells=data))
        return (
            names,
            rows,
            dict(
                table=table,
                sql=query,
                order=sorting,
                locator="primary key" if pk else "rowid",
                declared={k: v for k, v, _ in fields},
                sqlite_version=sqlite3.sqlite_version,
            ),
        )
    finally:
        db.close()


def snapshot(path, *, table=None, sheet=None, listing=False):
    path = Path(path).resolve()
    need(path.is_file(), "A regular input file is required")
    ext = path.suffix.lower()
    digest = hashfile(path)
    meta = {}
    need(not table or ext in (".db", ".sqlite", ".sqlite3"), "table only applies to SQLite")
    need(not sheet or ext == ".xlsx", "sheet only applies to XLSX")
    if ext in (".csv", ".tsv"):
        with path.open(encoding="utf-8-sig", newline="") as f:
            items = csv.reader(f, delimiter="," if ext == ".csv" else "\t", strict=True)
            names, rows = from_rows(items, "record:")
        meta = {"locator": "one-based logical record, including header"}
    elif ext == ".json":
        doc = loads(path.read_text(encoding="utf-8-sig"))
        need(
            isinstance(doc, list) and doc and isinstance(doc[0], dict),
            "Expected a JSON array of objects",
        )
        names = valid_header(list(doc[0]))
        rows = []
        for i, obj in enumerate(doc):
            need(
                isinstance(obj, dict) and set(obj) == set(names), f"JSON row {i} has different fields"
            )
            rows.append(dict(at="/" + str(i), cells={k: atom(obj[k]) for k in names}))
        meta = {"locator": "zero-based JSON pointer"}
    elif ext == ".xlsx":
        import openpyxl

        book = openpyxl.load_workbook(path, read_only=True, data_only=False, keep_links=False)
        try:
            if listing and not sheet:
                return {"sheets": book.sheetnames}
            selected = sheet or (book.sheetnames[0] if len(book.sheetnames) == 1 else None)
            need(selected in book.sheetnames, "Specify one worksheet by name")

            def records():
                for line in book[selected].iter_rows():
                    need(
                        not any(c.data_type in {"f", "e"} for c in line),
                        "Formula or error cell. Export verified values with provenance first.",
                    )
                    yield [c.value for c in line]

            names, rows = from_rows(records(), selected + "!")
            meta = {
                "sheet": selected,
                "locator": "one-based worksheet row",
                "openpyxl": openpyxl.__version__,
            }
        finally:
            book.close()
    elif ext in (".db", ".sqlite", ".sqlite3"):
        value = database(path, table, listing)
        if isinstance(value, dict):
            return value
        names, rows, meta = value
    else:
        raise Issue("Supported inputs are CSV, TSV, JSON array, XLSX and SQLite")
    need(hashfile(path) == digest, "Input changed during reading")
    need(rows, "No data rows")
    need(len({r["at"] for r in rows}) == len(rows), "Duplicate source locator")
    return dict(file=path.name, sha256=digest, format=ext[1:], fields=names, meta=meta, rows=rows)


def inspect(path, **kwargs):
    src = snapshot(path, listing=True, **kwargs)
    if "rows" not in src:
        return src
    data = [r["cells"] for r in src.pop("rows")]
    columns = {}
    for field in src["fields"]:
        values = [r[field] for r in data]
        columns[field] = dict(
            types=sorted({type(x).__name__ for x in values}),
            blank=sum(x is None or x == "" for x in values),
            distinct=len(set(map(canonical, values))),
        )
    return dict(
        **src,
        count=len(data),
        columns=columns,
        identical_rows=len(data) - len(set(map(canonical, data))),
    )


def safe_text(x):
    text = str(x)
    if text.lstrip(" \r\n\t\ufeff\u200b").startswith(("=", "+", "-", "@", "＝", "＋", "－", "＠")):
        return "'" + text
    return text


def table_bytes(header, rows):
    out = io.StringIO(newline="")
    w = csv.writer(out, quoting=csv.QUOTE_ALL, lineterminator="\n")
    w.writerow(header)
    for row in rows:
        w.writerow(["" if x is None else safe_text(x) if isinstance(x, str) else x for x in row])
    return out.getvalue().encode("utf-8-sig")
