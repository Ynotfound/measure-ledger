"""Static, shareable summaries. No active content or network requests."""
from collections import defaultdict
from fractions import Fraction
from html import escape as esc
from math import floor, isfinite, log10
import unicodedata
from plan import as_text


def fit(text, width):
    used = 0
    for i, c in enumerate(text):
        used += 2 if unicodedata.east_asian_width(c) in "AWF" else 1
        if used > width:
            return text[:i] + "…"
    return text


def short(q, places):
    s = as_text(q, places)
    if len(s) > 13:
        return f"{float(q):.5e}"
    return s


def axis_labels(low, high):
    span = high - low or (abs(low) or Fraction(1))/5
    target = span*Fraction(11, 40)
    base = Fraction(10) ** floor(log10(float(target)))
    step = next(base*m for m in (1, 2, Fraction(5, 2), 3, 4, 5, 6, 8, 10, 20) if base*m >= target)
    mid = (low + high) / 2
    center = round(mid/base)*base
    if max(high-center, center-low) >= 2*step:
        center = mid
    lo, hi = center-2*step, center+2*step
    marks = [lo + step*i for i in range(5)]
    for decimals in range(11):
        labels = [short(x, decimals) for x in marks]
        if all(Fraction(s) == x for x, s in zip(marks, labels)):
            return lo, hi, labels, False

    def compact(x):
        return "0" if not x else f"{float(x):.5e}"

    labels = [compact(x) for x in marks]
    if len(set(labels)) == 5:
        return lo, hi, labels, False
    return lo, hi, [compact(i*step) for i in range(5)], True


def chart(metric, stats, dp, join):
    data = [g for g in stats["groups"] if g["n"]]
    if not data:
        return None
    low = min(Fraction(g["exact"]["min"]) for g in data)
    high = max(Fraction(g["exact"]["max"]) for g in data)
    lo, hi, labels, offset = axis_labels(low, high)
    height = 172 + 58 * len(data)
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" role="img" aria-labelledby="name desc" '
           f'viewBox="0 0 980 {height}" width="980" height="{height}">',
           f'<title id="name">{esc(metric)} ({esc(stats["unit"])})</title>',
           '<desc id="desc">Observed minima and maxima with per-record means.'
           + (' Diamonds show means after repeated matches.' if join else '') + '</desc>',
           '<rect width="100%" height="100%" fill="#ffffff" rx="8"/>',
           '<g font-family="system-ui, sans-serif" fill="#183036" font-size="15">']
    def label(x, y, txt, style=""):
        out.append(f'<text x="{x}" y="{y}" {style}>{esc(str(txt))}</text>')
    def xat(q):
        return round(220 + 454 * float((Fraction(q)-lo)/(hi-lo)), 3)
    label(22, 32, fit(metric + "   /   " + stats["unit"], 36), 'font-size="18" font-weight="700"')
    tip = 'Line  min–max     ●  Mean'
    if join:
        tip += '     ◇  Repeated matches'
    label(954, 32, tip, 'text-anchor="end" fill="#385460" font-size="14"')
    end = height - 78
    for i, t in enumerate(labels):
        x = 220 + i*113.5
        out.append(f'<path d="M{x},73V{end}" stroke="#e6edec" stroke-dasharray="4 3"/>')
        label(x, end+22, t, 'fill="#51676a" text-anchor="middle" font-size="13"')
    for x, s in [(22, "GROUP"), (765, "N"), (856, "MEAN"), (954, "REPEATED" if join else "MEDIAN")]:
        label(x, 64, s, 'fill="#526669" font-size="12" font-weight="600"'
              + (' text-anchor="end"' if x != 22 else ''))
    for i, g in enumerate(data):
        y = 98 + i * 58
        ex = g["exact"]
        left, right = xat(ex["min"]), xat(ex["max"])
        center, repeated = xat(ex["mean"]), xat(ex["expanded_mean"])
        out.append(f'<g><title>{esc(g["group"])} · n = {g["n"]}. Mean {esc(ex["mean"])}</title>')
        label(22, y+6, fit(g["group"], 15), 'font-weight="600"')
        out.append(f'<path d="M{left},{y}H{right} M{left},{y-5}v10 M{right},{y-5}v10" '
                   'stroke="#67918f" stroke-width="2.2"/>')
        out.append(f'<circle cx="{center}" cy="{y}" r="6" fill="#00786c"/>')
        if join:
            out.append(f'<path d="M{repeated},{y-11}l11,11 -11,11 -11,-11Z" fill="none" '
                       'stroke="#be541e" stroke-width="2.4"/>')
        last = ex["expanded_mean"] if join else ex["median"]
        for x, number in [(765, g["n"]), (856, short(Fraction(ex["mean"]), dp)),
                          (954, short(Fraction(last), dp))]:
            label(x, y+6, number, 'text-anchor="end" font-size="13" font-family="monospace"')
        out.append('</g>')
    note = "Each line spans the smallest and largest recorded values."
    if offset:
        note = "Axis values are offsets from " + str(lo) + ". Endpoints are observations."
    label(22, height-18, fit(note, 115), 'fill="#506769" font-size="13"')
    out.append("</g></svg>")
    return "".join(out) + "\n"


ROUTES = dict(missing_identity="No observation ID", repeated_identity="Non-unique observation ID",
              missing_key="Missing join key", unmatched="No matching key", missing_label="No group label",
              conflicting_labels="Conflicting groups", repeated_label="Repeated group, held by rule",
              missing="Missing value", invalid_number="Invalid decimal", unknown_unit="Unmapped unit",
              out_of_range="Outside declared bounds")


def _fmt(v, dp):
    if v is None:
        return "—"
    if isinstance(v, float) and isfinite(v):
        return as_text(Fraction(str(v)), dp)
    return as_text(Fraction(v), dp)


def _stat_table(stats, dp):
    fields = ["n", "mean", "median", "sample_sd", "min", "q1", "q3", "max", "expanded_n", "expanded_mean"]
    headings = ["n", "Mean", "Median", "SD", "Min", "Q1", "Q3", "Max", "Pairs", "Repeated mean"]
    out = ['<div class="scroll"><table><thead><tr><th>Group</th>' +
           "".join(f"<th>{k}</th>" for k in headings) + "</tr></thead><tbody>"]
    for row in stats["groups"]:
        out.append(f'<tr><th scope="row">{esc(row["group"])}</th>')
        for k in fields:
            value = row["exact"].get(k, row[k])
            s = str(value) if k in ("n", "expanded_n") else _fmt(value, dp)
            out.append(f'<td>{s}</td>')
        out.append("</tr>")
    out.append("</tbody></table></div>")
    return "".join(out)


def _routes(log, column):
    held = defaultdict(list)
    for item in log:
        code = item["cells"][column]["route"]
        if code != "ok":
            held[code].append(item["record"])
    if not held:
        return ""
    lines = [f'<details><summary>{sum(map(len, held.values()))} held records · view reasons</summary><ul>']
    for code, ids in sorted(held.items()):
        locations = ", ".join(str(x) for x in ids[:12]) + ("…" if len(ids) > 12 else "")
        lines.append(f"<li>{ROUTES[code]} · {len(ids)} <small>Data records {locations}</small></li>")
    return "".join(lines) + "</ul></details>"


def _evidence(log, buckets, metric):
    matched = {b["id"]: b for b in buckets["buckets"]}
    rows = [r for r in log if r["multiplicity"] > 1 and r["cells"][metric]["route"] == "ok"]
    if not rows:
        return ""
    out = [f'<details open><summary>Observations with multiple matches · {len(rows)}</summary>']
    for r in rows[:8]:
        ids = matched[r["bucket"]]["lookup_records"]
        display = ", ".join(map(str, ids[:12])) + ("…" if len(ids) > 12 else "")
        out.append(f'<p>Data record <b>{r["record"]}</b> → lookup records <b>{display}</b>. '
                   f'Counted once for {esc(r["group"])}.</p>')
    if len(rows) > 8:
        out.append("<p>First eight shown. See rows.jsonl and mapping.json for every match.</p>")
    return "".join(out) + "</details>"


STYLE = """
*{box-sizing:border-box}body{margin:0;background:#f4f5ef;color:#193434;font:16px/1.55 system-ui,sans-serif}
main{width:min(1100px,94%);margin:auto;padding:32px 0 64px}header{display:flex;justify-content:space-between;
border-bottom:2px solid #183637;font-weight:700;letter-spacing:.09em;color:#234244;font-size:13px;padding-bottom:14px}
h1,h2{font-family:Georgia,serif;line-height:1.1;letter-spacing:-.02em;overflow-wrap:anywhere}
h1{font-size:clamp(32px,5vw,55px);margin:28px 0 14px}h2{font-size:32px;margin:0 0 10px}
dl{display:grid;grid-template-columns:repeat(auto-fit,minmax(145px,1fr));gap:4px;margin:25px 0}
dl div{background:#e3ece7;padding:14px 20px}dt{font-size:14px;color:#4a6260}dd{font-size:32px;line-height:1.4;
font-weight:610;font-variant-numeric:tabular-nums;margin:0;color:#006759}article{padding:clamp(14px,2.6vw,32px);
margin:20px 0;background:white;border-radius:14px;border:1px solid #dde4df}p{margin:8px 0;overflow-wrap:anywhere}
a{color:#10675e}small,footer,.note{color:#536561;font-size:14px}.scroll{overflow-x:auto}
table{width:100%;border-collapse:collapse;text-align:right;font-size:14px;font-variant-numeric:tabular-nums}
tr{border-bottom:1px solid #e4e9e7}th,td{white-space:nowrap;padding:8px 7px}th:first-child{text-align:left}
.call{background:#fff4df;padding:14px 18px;border-left:4px solid #bf5629;color:#653018;margin-top:14px}
details{padding:13px 0;border-bottom:1px solid #dee6e3}details p{margin:6px 20px}summary{cursor:pointer;
font-weight:600;color:#1d5351}small{display:block}ul{padding-left:22px}li{margin-bottom:8px}
svg{display:block;width:100%;min-width:690px;height:auto;margin:8px auto}footer{margin-top:24px}
@media print{body{background:white}main{width:100%;padding:0}article{break-inside:avoid;padding:8px}
.scroll{overflow:visible}svg{min-width:0}table{font-size:9px}th,td{padding:5px 2px}}
"""


def report(plan, summary, log, buckets):
    files = {}
    join, dp = summary["join"], plan.get("digits", 3)
    out = ['<!doctype html><html lang="en"><meta charset="utf-8">',
           '<meta name="viewport" content="width=device-width,initial-scale=1">',
           '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'">',
           f'<title>{esc(summary["title"])} · Join Audit</title><style>{STYLE}</style>',
           '<main><header><span>JOIN AUDIT &nbsp; / &nbsp; 01</span>'
           f'<span>{summary["status"].upper()}</span></header><h1>{esc(summary["title"])}</h1>']
    if join:
        out.append('<p>Each retained observation has weight one. The comparison repeats those same '
                   'observations for every lookup match, holding exclusions fixed.</p>')
    else:
        out.append('<p>Each retained observation has weight one. No lookup table was used.</p>')
    counters = [("Input records", "total"), ("All metrics kept", "kept_all"),
                ("All metrics held", "held_all")]
    if join:
        counters += [("Raw inner pairs", "raw_pairs"), ("Excess copies", "excess_copies")]
    out.append("<dl>" + "".join(f'<div><dt>{t}</dt><dd>{summary[k]}</dd></div>'
                                for t, k in counters) + "</dl>")
    if summary["kept_any"] != summary["kept_all"]:
        out.append(f'<p>{summary["kept_any"]-summary["kept_all"]} records contribute only to some metrics.</p>')
    if join:
        out.append(f'<small>Raw pairs precede quality checks. Excess copies count matches beyond the first. '
                   f'Unreferenced keyed lookup records {summary["unreferenced_lookup"]}. '
                   f'Lookup records without a key {summary["lookup_without_key"]}.</small>')
    if not plan["data"].get("grain"):
        out.append('<p class="call">No observation key declared. Equal input rows count separately.</p>')
    for index, (col, stats) in enumerate(sorted(summary["metrics"].items()), 1):
        out.append(f'<article><h2>{esc(col)} &nbsp;·&nbsp; {esc(stats["unit"])}</h2>'
                   f'<p>{stats["kept"]} observations kept · {stats["held"]} held for review</p>')
        if not stats["kept"]:
            out.append('<p class="call">No usable observations. No estimate was calculated.</p>')
        if stats["changes"]:
            first = stats["changes"][0]
            more = len(stats["changes"]) - 1
            out.append(f'<p class="call"><b>Group order changed.</b> '
                       f'For {esc(first["a"])} minus {esc(first["b"])}, '
                       f'the mean difference is <b>{_fmt(first["gap"], dp)}</b> per observation '
                       f'and <b>{_fmt(first["expanded_gap"], dp)}</b> after repeating matches.'
                       + (f' See summary.json for {more} other comparisons.' if more else "") + '</p>')
        svg = chart(col, stats, dp, join)
        if svg:
            files[f"range-{index:02d}.svg"] = svg
            inline = svg.replace('id="name"', f'id="name{index}"').replace('id="desc"', f'id="desc{index}"')
            inline = inline.replace('aria-labelledby="name desc"', f'aria-labelledby="name{index} desc{index}"')
            out.append('<div class="scroll">' + inline + '</div>')
        if stats["groups"]:
            out.append(_stat_table(stats, dp))
        out.append(_evidence(log, buckets, col))
        out.append(_routes(log, col))
        out.append('</article>')
    out.append('<footer><p>SD uses n − 1 and is undefined for singleton groups. Quartiles use linear '
               'interpolation at (n − 1)p. Dashes indicate missing estimates. The last two table columns '
               'reuse each row once when no lookup is supplied. All comparisons are descriptive.</p>'
               '<p>Record numbers start at 1 in each logical snapshot, excluding headers. The local evidence '
               'folder contains the full snapshots, plan and row decisions. Review labels and small groups '
               'before sharing this page.</p></footer></main></html>\n')
    files["report.html"] = "".join(out)
    return files
