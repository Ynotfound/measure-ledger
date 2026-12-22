"""Normalize published measurements without inferring a unit or filling gaps."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from fractions import Fraction
import re

VERSION = "1.0.0"


class InputError(ValueError):
    """A structural problem. No output may be advertised as clean."""


def require(ok, message):
    if not ok:
        raise InputError(message)


def text(v):
    """Trim storage padding. Keep case, internal spaces and leading zeros."""
    if v is None:
        return ""
    require(
        isinstance(v, (str, int, Decimal)) and not isinstance(v, bool),
        "use scalar text or exact numbers for source cells",
    )
    return str(v).strip(" \t\r\n\u00a0\u202f\u3000\ufeff")


def exact(value):
    """Parse a finite decimal without depending on ambient decimal precision."""
    v = text(value)
    if len(v) > 160 or not re.fullmatch(
        r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]{1,3})?", v
    ):
        raise ValueError("invalid decimal")
    try:
        n = Decimal(v)
    except InvalidOperation as exc:
        raise ValueError("invalid decimal") from exc
    if not n.is_finite() or abs(n.as_tuple().exponent) > 250 or abs(n.adjusted()) > 250:
        raise ValueError("out of supported range")
    return Fraction(n)


def scale(x):
    """Rules may specify exact ratios, including 5/9 and affine offsets."""
    parts = text(x).split("/")
    if len(parts) == 1:
        return exact(parts[0])
    if len(parts) == 2:
        den = exact(parts[1])
        if den:
            return exact(parts[0]) / den
    raise InputError("invalid unit ratio")


def render(x, places=None, rounding="half_even"):
    """Render once at the boundary. Keep exact ratios for comparisons."""
    if places is None:
        den = x.denominator
        places = 0
        for prime in (2, 5):
            n = 0
            while den % prime == 0:
                den //= prime
                n += 1
            places = max(n, places)
        if den != 1:
            return None
    q, rem = divmod(abs(x.numerator) * 10**places, x.denominator)
    if 2 * rem > x.denominator or (2 * rem == x.denominator and (rounding == "half_up" or q % 2)):
        q += 1
    s = str(q).zfill(places + 1)
    return ("-" if x < 0 and q else "") + (s[:-places] + "." + s[-places:] if places else s)


# Limit folding to number glyphs. In particular, do not collapse units or
# superscripts with blanket NFKC, or mistake an em dash for zero.
DIGITS = str.maketrans("０１２３４５６７８９．，＋－ｅＥ−", "0123456789.,+-eE-")


def parse_number(value, rule):
    s = text(value).translate(DIGITS)
    point, group = rule.get("decimal", "."), rule.get("group")
    if group == " ":
        s = s.replace("\u00a0", " ").replace("\u202f", " ")
    whole = r"[0-9]+"
    if group:
        whole = r"(?:[0-9]+|[0-9]{1,3}(?:" + re.escape(group) + r"[0-9]{3})+)"
    dot = re.escape(point)
    pattern = (
        r"[+-]?(?:"
        + whole
        + "(?:"
        + dot
        + r"[0-9]*)?|"
        + dot
        + r"[0-9]+)(?:[Ee][+-]?[0-9]{1,3})?"
    )
    if len(s) > 180 or not re.fullmatch(pattern, s):
        raise ValueError("ambiguous or malformed number")
    if group:
        s = s.replace(group, "")
    return exact(s.replace(point, "."))


def load_maps(d, label):
    require(isinstance(d, dict), label + " must be an object")
    require(
        all(k == text(k) and isinstance(v, str) and text(v) == v and v for k, v in d.items()),
        label + " keys and values must be unpadded text",
    )
    return d


def only(mapping, keys, where):
    require(
        isinstance(mapping, dict) and not set(mapping).difference(keys.split()),
        "unsupported parameter in " + where,
    )


def validate(rules):
    only(
        rules,
        "keys metric value unit flag source key_rules aliases metrics missing flags "
        "encoding delimiter basis",
        "rules",
    )
    keys = rules.get("keys")
    require(isinstance(keys, list) and keys, "provide at least one key column")
    names = keys + [rules.get(k) for k in ("metric", "value", "unit")]
    names.extend(rules[k] for k in ("flag", "source") if k in rules)
    require(
        all(isinstance(k, str) and k.strip() == k and k for k in names)
        and len(names) == len(set(names)),
        "provide distinct column names",
    )
    dims = rules.get("key_rules", {})
    require(isinstance(dims, dict) and set(dims) <= set(keys), "key rule requires a declared key")
    for spec in dims.values():
        only(spec, "collapse casefold map allowed", "key_rules")
        require(
            all(isinstance(spec.get(k, False), bool) for k in ("casefold", "collapse")),
            "invalid key flags",
        )
        load_maps(spec.get("map", {}), "key map")
        if "allowed" in spec:
            allowed = spec["allowed"]
            require(
                isinstance(allowed, list)
                and allowed
                and all(isinstance(v, str) and v for v in allowed),
                "invalid key domain",
            )
    metrics = rules.get("metrics")
    require(isinstance(metrics, dict) and metrics, "empty metric dictionary")
    aliases = load_maps(rules.get("aliases", {}), "aliases")
    require(
        set(aliases.values()) <= set(metrics)
        and not set(aliases).intersection(metrics)
        and "" not in aliases,
        "ambiguous or unknown metric alias",
    )
    load_maps(rules.get("missing", {}), "missing")
    require(
        set(load_maps(rules.get("flags", {}), "flags").values())
        <= {"pass", "warn", "review", "exclude"},
        "unknown quality action",
    )
    require(not rules.get("flags") or "flag" in rules, "quality actions require a flag column")
    require(rules.get("delimiter", ",") in (",", "\t", ";", "|"), "unsupported delimiter")
    require(
        rules.get("encoding", "utf-8-sig")
        in ("utf-8", "utf-8-sig", "utf-16", "gb18030", "cp1252"),
        "unsupported source encoding",
    )
    for name, spec in metrics.items():
        require(isinstance(name, str) and name and text(name) == name, "invalid metric name")
        only(
            spec,
            "target units decimal group lower upper range_action integer missing flags places "
            "rounding inline basis",
            "metrics/" + name,
        )
        unit = spec.get("target")
        require(isinstance(unit, str) and unit and text(unit) == unit, "missing target unit")
        require(
            spec.get("decimal", ".") in (".", ",")
            and spec.get("group") in (None, ",", ".", " ", "'")
            and spec.get("group") != spec.get("decimal", "."),
            "invalid numeric separators",
        )
        require(
            spec.get("range_action", "review") in ("review", "exclude", "warn"),
            "invalid range action",
        )
        require(
            type(spec.get("places", 0)) is int and 0 <= spec.get("places", 0) <= 80,
            "invalid places",
        )
        require(spec.get("rounding", "half_even") in ("half_up", "half_even"), "unknown rounding")
        require(
            all(isinstance(spec.get(k, False), bool) for k in ("integer", "inline")),
            "invalid boolean",
        )
        load_maps(spec.get("missing", {}), "metric missing")
        flags = load_maps(spec.get("flags", {}), "metric flags")
        require(
            set(flags.values()) <= {"pass", "warn", "review", "exclude"},
            "unknown metric quality action",
        )
        require(not flags or "flag" in rules, "metric quality actions require a flag column")
        if "flag" in rules:
            require(flags or rules.get("flags"), "supply quality rules for every metric")
        bounds = {k: scale(spec[k]) for k in ("lower", "upper") if k in spec}
        require(len(bounds) < 2 or bounds["lower"] <= bounds["upper"], "reversed bounds")
        conversions = spec.get("units", {})
        require(isinstance(conversions, dict), "units must be an object")
        for alias, conversion in conversions.items():
            require(text(alias) == alias, "padded source unit")
            factor, offset = transform(conversion)
            require(factor != 0, "zero multiplier")
            if alias == unit:
                require((factor, offset) == (1, 0), "the target unit must be an identity")
    return names


def transform(spec):
    if isinstance(spec, list):
        require(len(spec) == 2, "affine transform needs [factor, offset]")
        return scale(spec[0]), scale(spec[1])
    return scale(spec), Fraction(0)


def dimension(value, spec):
    key = text(value)
    if spec.get("collapse"):
        key = " ".join(key.split())
    if spec.get("casefold"):
        key = key.casefold()
    return spec.get("map", {}).get(key, key)


def quantity(raw, mark, spec):
    """Resolve *only* suffixes in the current metric's literal unit table."""
    s = text(raw)
    try:
        return parse_number(s, spec), mark, None
    except ValueError:
        if not spec.get("inline"):
            raise
    allowed = set(spec.get("units", {})) | {spec["target"]}
    for suffix in sorted(allowed - {""}, key=lambda x: (-len(x), x)):
        if not s.endswith(suffix):
            continue
        try:
            number = parse_number(s[: -len(suffix)], spec)
        except ValueError:
            continue
        return number, mark or suffix, suffix
    raise ValueError("unrecognized inline value")


def evaluate(row, pos, rules, locator):
    """Return the provisional decision, retaining the source and all findings."""
    entry = {
        "row": pos,
        "locator": locator,
        "raw": row,
        "key": {},
        "metric": None,
        "state": "candidate",
        "unit": None,
        "value": None,
        "exact": None,
        "issues": [],
        "changes": [],
    }

    def note(field, code, severity, **extra):
        entry["issues"].append(dict(field=field, code=code, severity=severity, **extra))

    def change(field, code, after, **extra):
        entry["changes"].append(dict(field=field, code=code, after=after, **extra))

    # Distinct IDs are not interchangeable. Only dictionary-sanctioned folds
    # may merge distinct strings. The ordinal remains unique in either case.
    for field in rules["keys"]:
        spec = rules.get("key_rules", {}).get(field, {})
        v = dimension(row[field], spec)
        entry["key"][field] = v
        if not v or "\ufffd" in v:
            note(field, "missing_key" if not v else "damaged_key", "review")
        elif "allowed" in spec and v not in spec["allowed"]:
            note(field, "outside_key_domain", "review")
        if v != row[field]:
            change(field, "map_key", v)
    if "source" in rules:
        src = text(row[rules["source"]])
        entry["source"] = src
        if not src or "\ufffd" in src:
            note(rules["source"], "unusable_reference", "review")

    mf, vf, uf = (rules[k] for k in ("metric", "value", "unit"))
    original = text(row[mf])
    metric = rules.get("aliases", {}).get(original, original)
    entry["metric"] = metric
    if row[mf] != metric:
        change(mf, "map_metric", metric)
    m = rules["metrics"].get(metric)
    if not m:
        note(mf, "unknown_metric", "review")
    else:
        entry["basis"] = m.get("basis", rules.get("basis"))
        entry["unit"] = m["target"]
        if "flag" in rules:
            col = rules["flag"]
            flag = text(row[col])
            action = {**rules.get("flags", {}), **m.get("flags", {})}.get(flag)
            if action != "pass":
                note(col, "qc_" + (action or "unknown"), action or "review", flag=flag)

        raw = text(row[vf])
        mark = text(row[uf])
        missing = {**rules.get("missing", {}), **m.get("missing", {})}
        aliases = {m["target"]: "1", **m.get("units", {})}
        value = None
        if raw in missing or not raw:
            note(vf, "missing_value", "missing", reason=missing.get(raw, "blank"))
        elif re.match(r"^(?:[<>≤≥]|[＜＞])", raw):
            note(vf, "censored_value", "review")
        elif "\ufffd" in raw:
            note(vf, "damaged_text", "review")
        else:
            try:
                value, mark, inline = quantity(raw, mark, m)
            except ValueError:
                note(vf, "unparsed_value", "review")
            else:
                if inline is not None:
                    if inline != mark:
                        # Different names may denote the very same conversion.
                        if (
                            inline not in aliases
                            or mark not in aliases
                            or transform(aliases[inline]) != transform(aliases[mark])
                        ):
                            note(uf, "unit_disagreement", "review", embedded=inline)
                            value = None
                    else:
                        change(uf, "read_suffix", inline)

        if mark not in aliases or "\ufffd" in mark:
            note(uf, "unknown_unit" if mark else "blank_unit", "review")
        elif value is not None:
            factor, offset = transform(aliases[mark])
            target = value * factor + offset
            entry["conversion"] = {
                "from": mark,
                "number": str(value),
                "factor": str(factor),
                "offset": str(offset),
            }
            entry["exact"] = str(target)
            display = render(target, m.get("places"), m.get("rounding", "half_even"))
            if display is None:
                note(vf, "precision_rule_needed", "review")
            else:
                entry["value"] = display
                if display != row[vf] or factor != 1 or offset:
                    change(vf, "convert" if factor != 1 or offset else "parse", display)
                if "places" in m and Fraction(display) != target:
                    change(
                        vf,
                        "round",
                        display,
                        mode=m.get("rounding", "half_even"),
                        places=m["places"],
                    )
                if row[uf] != m["target"]:
                    change(uf, "map_unit", m["target"])
            if m.get("integer") and target.denominator != 1:
                note(vf, "not_integer", "review")
            for bound in ("lower", "upper"):
                if bound not in m:
                    continue
                limit = scale(m[bound])
                if target < limit if bound == "lower" else target > limit:
                    note(
                        vf, "outside_" + bound, m.get("range_action", "review"), bound=str(limit)
                    )

    levels = {i["severity"] for i in entry["issues"]}
    entry["state"] = next(
        (s for s in ("exclude", "review", "missing") if s in levels), "candidate"
    )
    return entry


def identity(item):
    return tuple(sorted(item["key"].items())), item["metric"]


def reconcile(rows, rules, locators=None):
    """Classify every observation. Never average or choose a conflicting value."""
    names = validate(rules)
    require(isinstance(rows, list) and rows, "empty table or wrong shape")
    if locators is None:
        locators = ["/" + str(i) for i in range(len(rows))]
    require(
        len(locators) == len(rows) and len(set(locators)) == len(rows),
        "need a unique locator per observation",
    )
    entries, groups = [], {}
    for pos, (raw, loc) in enumerate(zip(rows, locators), 1):
        require(
            isinstance(raw, dict) and all(k in raw for k in names),
            f"record {pos} is missing a declared field",
        )
        item = evaluate(raw, pos, rules, loc)
        entries.append(item)
        if item["state"] == "candidate":
            groups.setdefault(identity(item), []).append(item)
    duplicate_sets = []
    for group in groups.values():
        if len(group) < 2:
            group[0]["state"] = "keep"
            continue
        same = len({i["exact"] for i in group}) == 1
        # Prefer an observation without warnings. Break ties by source order.
        anchor = min(group, key=lambda i: (len(i["issues"]), i["row"])) if same else None
        members = [r["row"] for r in group]
        ref = len(duplicate_sets) + 1
        duplicate_sets.append(
            dict(
                group=ref,
                rows=members,
                chosen=anchor["row"] if anchor else None,
                reason="same_exact_value" if same else "contradictory_values",
            )
        )
        for item in group:
            item["group"] = ref
            if anchor is None:
                item["state"] = "conflict"
                item["issues"].append(
                    dict(field=rules["value"], code="conflicting_value", severity="review")
                )
            elif item is anchor:
                item["state"] = "keep"
            else:
                item["state"] = "duplicate"
                item["same_as"] = anchor["row"]
    return entries, duplicate_sets
