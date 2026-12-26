"""Independently re-read a delimited text span. Never search for the claimed number."""
from __future__ import annotations

from ex_io import loads, shape, require, text, MAX_ROWS
from ex_rules import canonical
from ex_tables import index_tables, unpack_index
from ex_values import LANG, Invalid


class Evidence:
    def __init__(self, files, rules):
        self.index = {}
        self.by_place = {}
        self.items = {}
        self.readings = {}
        self.used = set()
        self.required = False
        self.tables = []
        if not rules.evidence:
            return
        self.required = rules.evidence["policy"] == "required"
        items, tables = unpack_index(loads(files.read(rules.evidence["file"])))
        require(type(items) is list and len(items) <= MAX_ROWS, "expected anchor array")
        spans = {}
        reserved = {x["file"] for x in rules.sources} | {files.plan_name, rules.evidence["file"]}
        for i, ref in enumerate(items, 1):
            shape(ref, ("paper", "place", "metric", "context", "numbers",
                        "file", "line", "before", "after", "unit"))
            shape(ref["context"], rules.context)
            ident = {k: ref[k] for k in ("paper", "place", "metric")} | ref["context"]
            for field, v in ident.items():
                require(canonical(v, field) not in rules.aliases.get(field, {})
                        and v not in rules.missing, f"anchor {i} needs canonical {field}")
            key = rules.key(ident)
            require(key not in self.index, f"duplicate anchor identity at {i}")
            require(ref["metric"] in rules.metrics, f"unknown anchor metric at {i}")
            require(text(ref["numbers"]) in LANG, "bad evidence number convention")
            require(isinstance(ref["before"], str) and isinstance(ref["after"], str),
                    "anchor fragments must be strings")
            canonical(ref["unit"], "unit")
            require(text(ref["file"], "source text") not in reserved,
                    "use a separate text file for the original passage")
            require(type(ref["line"]) is int and ref["line"] > 0, "use 1-based evidence line")
            tag = f"S{i:05d}"
            self.index[key] = tag
            self.by_place.setdefault(key[:2], []).append(tag)
            item = self.items[tag] = {"identity": ident, "file": ref["file"],
                                      "line": ref["line"], "numbers": ref["numbers"]}
            try:
                self.readings[tag] = read_span(files, rules.metrics[ref["metric"]], ref, item)
                span = (ref["file"], ref["line"], *item["span"])
                previous = spans.setdefault(span, tag)
                if tag != previous:
                    for k in (previous, tag):
                        self.items[k]["error"] = "E02.shared_span"
                        self.readings.pop(k, None)
            except Invalid as e:
                item["error"] = str(e)
            except (OSError, ValueError) as e:
                item["error"] = "E01.unavailable_text"
                item["detail"] = type(e).__name__

        if tables:
            reserved.update(ref["file"] for ref in items)
            self.tables = index_tables(self, files, rules, tables, reserved)

    def compare(self, key, reading, flags):
        if key is None:
            return {"status": "unlinked"}
        tag = self.index.get(key)
        if tag is None:
            nearby = self.by_place.get(key[:2])
            if nearby:
                flags.append("E02.context_mismatch")
                return {"status": "context_mismatch", "nearby": nearby[:8], "count": len(nearby)}
            if self.required:
                flags.append("E01.no_anchor")
            return {"status": "locator_only"}
        self.used.add(tag)
        if tag not in self.readings:
            flags.append(self.items[tag]["error"])
            return {"status": "source_problem", "anchor": tag}
        if reading is None:
            return {"status": "not_compared", "anchor": tag}
        other = self.readings[tag]
        if reading != other:
            flags.append("E03.kind_mismatch" if reading.kind != other.kind else "E03.value_mismatch")
            result = {"status": "mismatch", "anchor": tag}
            item = self.items[tag]
            if "column" in item and reading.kind == other.kind:
                c = item["conversion"]
                if reading.encoded(c["places"])["display"] == c["result"]["display"]:
                    result["rounding_collision"] = True
            return result
        return {"status": "matched", "anchor": tag}


def clipped(left, right):
    """Reject common ways to hide a sign, inequality or component outside a span."""
    prefixes = ("<", ">", "≤", "≥", "≤=", "≥=", "<=", ">=", "＜", "＞", "±", "+",
                "-", "−", "–", "—", "~", "～", "至", "…", "×", "^", "+/-",
                "＋", "－", "﹣", "≈", "≃", "≲", "≳", "≪", "≫")
    # The left edge must be a standalone token, not a decimal or an exponent tail.
    if left and not (left[-1].isspace() or left[-1] in "=:|([{;：，；"):
        return True
    if left.rstrip().endswith(prefixes):
        return True
    if left.lower().rstrip().endswith((" to", " between", " under", " over", " less than",
                                       " more than", " up to", " at least", " at most")):
        return True
    if right and not (right[0].isspace() or right[0] in ",.;:|)]}。，；："):
        return True
    tail = right.lstrip()
    return tail.startswith(prefixes + ("to ", "至", "and ", "/", "·", "²", "³")) or (
        len(tail) > 1 and tail[0] in ".," and tail[1].isdigit())


def read_span(files, metric, ref, item):
    line = files.line(ref["file"], ref["line"])
    if len(line) > 4096:
        raise Invalid("E01.long_line")
    left, right = ref["before"], ref["after"]
    start, end = len(left), len(line) - len(right)
    if not line.startswith(left) or not line.endswith(right) or start >= end:
        raise Invalid("E01.drift")
    if clipped(left, right):
        raise Invalid("E01.cut_boundary")
    span = line[start:end]
    item.update(text=line, span=[start, end], excerpt=span)
    suffix = " " + ref["unit"]
    if not span.endswith(suffix):
        raise Invalid("E01.unit_boundary")
    try:
        y, steps = metric.convert(span[:-len(suffix)], ref["unit"], ref["numbers"])
    except Invalid as e:
        item["parse_error"] = str(e)
        raise Invalid("E01.unreadable_value") from e
    item["conversion"] = steps
    if not y.inside(metric.lo, metric.hi):
        raise Invalid("E01.source_outside_limits")
    return y
