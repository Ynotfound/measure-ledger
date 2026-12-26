"""Render the denominator changes and source record numbers in a portable report."""

from fractions import Fraction
from html import escape

from plan import as_text
from tables import encode


def text(value):
    return escape(str(value), quote=True)


def label(q, places, signed=False):
    if q is None:
        return "—"
    v = Fraction(q)
    sign = "+" if signed and v > 0 else ""
    return f'<span title="Exact value {text(q)}">{sign}{as_text(v, places)}</span>'


def cell(heading, html):
    # Keep the real column headers for assistive tools. Repeat labels on small screens.
    return f'<td><span class="key" aria-hidden="true">{heading}</span><div>{html}</div></td>'


def movement(m, places):
    means = m["means"]
    if means["parts"] is None:
        return (
            "<p>No paired estimate. An overall difference can reflect a change of membership "
            "or missing measurements. Check the counts before interpreting it.</p>"
        )
    terms = means["parts"]
    series = [
        ("Left valid", "left_mean", None),
        ("Left paired", "paired_left", "left_composition"),
        ("Right paired", "paired_right", "paired_revision"),
        ("Right valid", "right_mean", "right_composition"),
    ]
    values = [Fraction(means[k]) for _, k, _ in series]
    lo, hi = min(values), max(values)

    # Keep huge offsets and very small changes distinct until projection.
    def project(x):
        return 50 if hi == lo else float(3 + 94 * (x - lo) / (hi - lo))

    counts = [
        m["validity"]["left"].get("ok", 0),
        means["paired_n"],
        means["paired_n"],
        m["validity"]["right"].get("ok", 0),
    ]
    rows = [
        '<div class="scroll"><table class="bridge"><thead><tr><th>Sample</th>'
        "<th>Mean</th><th>Change</th><th>Position on the same scale</th></tr></thead><tbody>"
    ]
    for idx, (name, key, part) in enumerate(series):
        delta = label(terms[part], places, True) if part else "—"
        cls = ' class="paired"' if part == "paired_revision" else ""
        x = project(values[idx])
        rows.append(
            f"<tr{cls}>"
            + cell("Sample", f"{name} · n = {counts[idx]:,}")
            + cell("Mean", label(means[key], places))
            + cell("Change", delta)
            + cell(
                "Position", f'<div class="axis" aria-hidden="true"><i style="left:{x:.5f}%"></i></div>'
            )
            + "</tr>"
        )
    rows.append("</tbody></table></div>")
    rows.append(
        "<p>Each change is measured from the preceding row. The middle change compares "
        "the same observations. The outer changes select and restore observations. "
        "All three add to the overall gap before rounding.</p>"
    )
    if lo == hi:
        rows.append("<p>All four means coincide. Opposing revisions can still cancel out.</p>")
    else:
        low = label(str(lo), places)
        high = label(str(hi), places)
        if as_text(lo, places) == as_text(hi, places):
            low, high = text(lo), text(hi)
        rows.append(
            f"<p>The dots share a scale from {low} to {high} "
            f"{text(m['unit'])}. Its endpoints are the smallest and largest means.</p>"
        )
    return "".join(rows)


def _detail(group):
    trouble = group.get("differences", {})
    if "common" in group:
        return f"Matches in common · {group['common']}"
    parts = []
    for col, why in trouble.items():
        a = why["state"].replace("_", " ")
        if "left" in why:
            a += f" ({why['left']} → {why['right']})"
        if "delta" in why:
            a += " (" + why["delta"] + ")"
        parts.append(f"{text(col)} · {text(a)}")
    return "<br>".join(parts) or "—"


def _refs(a):
    return (", ".join(map(str, a[:6])) + (f" + {len(a) - 6} more" if len(a) > 6 else "")) or "—"


def _detail_table(groups):
    out = [
        "<h2>Records to check</h2><p>First 40 groups with a difference or unresolved evidence. "
        "The numbers refer to rows in the two saved snapshots, starting at one. "
        "See groups.jsonl for every group and locators.jsonl for the original line ranges "
        "or database references. Snapshot numbers can differ from the source.</p>",
        '<div class="scroll"><table><thead><tr><th>Group</th><th>Left rows</th>'
        "<th>Right rows</th><th>Finding</th><th>Fields and exact changes</th></tr></thead><tbody>",
    ]
    n = 0
    for group in groups:
        if group["state"] == "equal":
            continue
        a, b = group["left"], group["right"]
        if "common" in group and len(a) == len(b):
            continue
        state = group["state"].replace("_", " ")
        out.append(
            "<tr>"
            + cell("Group", group["id"])
            + cell("Left rows", _refs(a))
            + cell("Right rows", _refs(b))
            + cell("Finding", state)
            + cell("Fields and exact changes", _detail(group))
            + "</tr>"
        )
        n += 1
        if n == 40:
            break
    if n == 0:
        out.append('<tr><td colspan="5">No row differences to list.</td></tr>')
    return "".join(out) + "</tbody></table></div>"


STYLE = """
*{box-sizing:border-box}
body{margin:auto;padding:3rem 4vw 4rem;max-width:68rem;color:#182f38;background:#f9faf7;
font:16px/1.5 system-ui,sans-serif;font-variant-numeric:tabular-nums;overflow-wrap:anywhere}
header{border-top:5px solid;padding:1.1rem 0 1.4rem;border-bottom:1px solid #c8d4ce}
small{font-size:.77rem;text-transform:uppercase;letter-spacing:.11em;color:#26655d;font-weight:700}
h1{font:normal clamp(2.1rem,5vw,3.2rem)/1.12 Georgia,serif;margin:.45em 0 .3em}
h2{font:normal 1.8rem/1.2 Georgia,serif;margin:2rem 0 1rem}
h3{margin:0;font-weight:600;font-size:1.15rem}
p{color:#3c5358;margin:.55rem 0;max-width:82ch}
.summary{display:grid;grid-template-columns:repeat(auto-fit,minmax(8rem,1fr));gap:1.2rem;margin:1.4rem 0}
.summary b{font-size:1.95rem;display:block;font-weight:550;color:#163e45}
.summary div{border-left:2px solid #99b7af;padding-left:.7rem;font-size:.83rem}
.metric{padding:1.4rem;border:1px solid #c8d4ce;background:white;margin:1rem 0}
.scroll{overflow:auto;margin:1rem 0}
table{border-collapse:collapse;text-align:left;width:100%;font-size:.93rem;min-width:34rem}
th,td{border-bottom:1px solid #d7dfd9;padding:.56rem .4rem;vertical-align:top}
th{font-weight:600;color:#43565e;font-size:.83rem}
.bridge td:nth-child(4){width:39%}
.bridge td:nth-child(2),.bridge td:nth-child(3){text-align:right;padding-right:1.8rem}
.paired{background:#ebf5ef;color:#135c4e;font-weight:650}.axis{position:relative;margin:.73rem .5rem .2rem;
height:1px;background:#9ab2ac}.axis i{position:absolute;transform:translate(-50%,-50%);
width:.7rem;height:.7rem;border-radius:50%;background:#246b65}
.paired .axis i{background:#b34921}footer{margin-top:2.3rem;padding-top:.7rem;border-top:2px solid}
.key{display:none}
@media screen and (max-width:43rem){
 body{padding:1.3rem 5vw 2rem}
 h1{font-size:2rem}
 .metric{padding:1rem}
 .metric h2{margin:.5rem 0}
 .summary{gap:.8rem;grid-template-columns:repeat(2,minmax(0,1fr))}
 .summary b{font-size:1.65rem}
 table,tbody,tr{display:block;min-width:0}
 thead{position:absolute;width:1px;height:1px;clip-path:inset(50%);overflow:hidden}
 tr{border-top:1px solid #99b7af;padding:.75rem .3rem}
 td,.bridge td:nth-child(n){display:grid;grid-template-columns:43% minmax(0,1fr);
 gap:.4rem;width:100%;border:none;padding:.21rem 0;text-align:right}
 td[colspan]{display:block;text-align:left}
 .key{display:block;text-align:left;font-size:.8rem;color:#43565e}
 .axis{margin-top:.6rem}
}
@media print{body{font-size:11pt;padding:0;background:white}.metric,tr{break-inside:avoid}
.scroll{overflow:visible}table{min-width:0;font-size:9pt}.axis i{border:3px solid}}
"""


def render(p, r, groups):
    places = p.get("digits", 3)
    a, b = [r["sources"][side] for side in ("left", "right")]
    status = r["status"].replace("_", " ").capitalize()
    title = text(p.get("title", "Source reconciliation"))
    keyed = r["comparison"] == "keyed"
    intro = (
        "Records are compared by exact key. Duplicate keys stay together for review. A mean uses only valid "
        "values of its own field. Paired means also require one record per key on each side."
    )
    if not keyed:
        intro = (
            "Counts compare complete rows after the declared conversions. Repeated values keep "
            "their multiplicity. This comparison cannot determine which individuals changed."
        )
    diff = "Changed groups" if keyed else "Unmatched rows"
    tiles = [
        ("Left records", a["n"]),
        ("Right records", b["n"]),
        ("Equal after conversion", r["exact"]),
        (diff, r["changed"]),
        ("Rows held apart", r["unpaired_for_review"]),
    ]
    note = (
        "Only the selected columns are compared. "
        f"Pairs matching only within tolerance · {r['within_tolerance']}. "
        f"Missing or invalid paired fields · {r['unresolved_pair_cells']}."
        if keyed
        else "Only the selected columns are compared. Incomplete rows stay separate."
    )
    counts = r["change_counts"]
    parts = f"Revised pairs {counts['revised']:,} · " if keyed else ""
    parts += f"Left only {counts['left_only']:,} · Right only {counts['right_only']:,}"
    figures = "".join(f"<div><b>{val:,}</b>{key}</div>" for key, val in tiles)
    out = [
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">',
        f"<title>{title}</title><style>{STYLE}</style></head><body>",
        f"<header><small>Join Audit · {r['comparison']} comparison</small><h1>{title}</h1>"
        f'<h3>{status}</h3><p>{intro}</p><div class="summary">{figures}</div>',
        f"<p><strong>{diff}</strong> · {parts}</p><p>{note}</p></header><h2>Selected columns</h2>",
    ]
    for side, info in [("Left", a), ("Right", b)]:
        keys = ", ".join(info["keys"]) or "none"
        omitted = ", ".join(info["omitted"]) or "none"
        out.append(
            f"<p><strong>{side}</strong> · keys {text(keys)} · excluded columns {text(omitted)}</p>"
        )
    out.append(
        '<div class="scroll"><table><thead><tr><th>Left</th><th>Right</th>'
        "<th>Valid left / right</th><th>Revised pairs</th><th>Within tolerance only</th>"
        "<th>Unresolved pairs</th></tr></thead><tbody>"
    )
    for f, m in sorted(r["fields"].items()):
        c = m["classified_pairs"]
        n = [m["validity"][side].get("ok", 0) for side in ("left", "right")]
        cells = "".join(
            cell(heading, c.get(k, 0) if keyed else "—")
            for heading, k in [
                ("Revised pairs", "revised"),
                ("Within tolerance only", "within_tolerance"),
                ("Unresolved pairs", "unresolved"),
            ]
        )
        out.append(
            "<tr>"
            + cell("Left", text(f))
            + cell("Right", text(b["columns"][f]))
            + cell("Valid left / right", f"{n[0]} / {n[1]}")
            + cells
            + "</tr>"
        )
    out.append("</tbody></table></div>")
    for f, m in sorted(r["fields"].items()):
        if "means" not in m:
            continue
        means, unit = m["means"], text(m["unit"])
        gap = label(means["gap"], places, True)
        paired = f" · Unique pairs {means['paired_n']}" if keyed else ""
        tolerance = f" · Absolute tolerance {label(m['atol'], places)} {unit}" if keyed else ""
        out.append(
            f'<section class="metric"><small>Right minus left · {unit}</small>'
            f"<h2>{text(f)} &nbsp; {gap}</h2>"
            f"<p>Left mean {label(means['left_mean'], places)} · Right mean "
            f"{label(means['right_mean'], places)}{paired}{tolerance}</p>"
            f"{movement(m, places)}</section>"
        )
    out.append(_detail_table(groups))
    out.append(
        "<footer><p>Overall means use every valid record, including ambiguous keys. "
        "The paired calculation excludes ambiguous keys. These are descriptive contrasts. "
        "Check units, missing markers and the observation type before using them. "
        "Exact numbers and counts are in summary.json. The table order is recorded "
        "in left.json and right.json.</p></footer></body></html>\n"
    )
    return "".join(out)


def artifacts(p, result, groups, version):
    return {
        "summary.json": encode(result),
        "groups.jsonl": "".join(map(encode, groups)),
        "report.html": render(p, result, groups),
        "run.json": encode(
            dict(
                version=version,
                python="3.10+",
                order=["snapshot", "project", "classify", "contrast", "render"],
                mode=p["mode"],
                inputs=result["sources"],
                accounting=result["accounting"],
            )
        ),
    }
