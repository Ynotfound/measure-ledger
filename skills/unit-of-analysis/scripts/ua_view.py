"""Deterministic local figures and report. Labels are escaped for both HTML and XML."""

from html import escape as h
from collections import Counter
import re
import unicodedata
from ua_io import canonical


TEAL = "#027568"
BLUE = "#405eae"
INK = "#112f38"
RED = "#b14321"


def clean(value):
    return h(re.sub(r"[\x00-\x1f\ufffe\uffff]", " ", str(value)))


def short(s, n=22):
    s = str(s)
    width = 0
    for i, ch in enumerate(s):
        width += 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
        if width > n:
            return s[: max(1, i - 1)] + "…"
    return s


def fmt(x, digits=5):
    if x is None:
        return "—"
    if not isinstance(x, (int, float)):
        return str(x)
    return format(x, f".{digits}g")


def pv(x):
    if x is None:
        return "—"
    return "< 1e−300" if x < 1e-300 else fmt(x, 4)


def ci(x):
    return "—" if x is None else "[" + ", ".join(fmt(v) for v in x) + "]"


def txt(x, y, value, fill=INK, anchor="start", size=14, bold=400):
    return (
        f'<text x="{x:g}" y="{y:g}" text-anchor="{anchor}" fill="{fill}" '
        f'font-size="{size}" font-weight="{bold}">{clean(value)}</text>'
    )


def line(x, y, end, ey, color, width=1):
    return f'<line x1="{x:g}" y1="{y:g}" x2="{end:g}" y2="{ey:g}" stroke="{color}" stroke-width="{width}"/>'


def figure(ep, level, paired=False):
    gs = ep["groups"]
    left, right = 207, 862
    rank = ep["method"] == "rank"
    height = 150 + len(gs) * 93
    title = f"{ep['label']} ({ep['unit']})"
    reading = "中位数与四分位距" if rank else f"均值与 {level * 100:g}% 逐组置信区间"
    if ep["blocks"]:
        reading = "暂缓推断，仅示保留值"
    legend = f"每点代表一个{'完整配对的单侧值' if paired else '独立单位'}    /    {reading}    /    朱红色点超出箱线图围栏，仍保留"
    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 960 {height}" '
        f'width="960" height="{height}" role="img" aria-labelledby="title desc">',
        f'<title id="title">{clean(title)}</title><desc id="desc">{clean(legend)}</desc>',
        '<rect width="100%" height="100%" fill="white"/>',
        '<g font-family="Arial,Microsoft YaHei,Noto Sans CJK SC,sans-serif">',
        txt(22, 31, short(title, 78), size=20, bold=700),
        txt(22, 57, legend, "#45616c", size=13),
    ]
    members = {g: [u for u in ep["units"][g] if u["included"]] for g in gs}
    extent = [u["value"] for group in members.values() for u in group]
    for g in gs:
        if not rank:
            extent.extend(ep["summary"][g].get("mean_ci") or [])
    if extent:
        a, b = min(extent), max(extent)
        pad = (b - a) * 0.07 if b != a else max(0.01, abs(a) * 0.01)
        low, high = a - pad, b + pad

        def xpos(x):
            return left + (right - left) * (x - low) / (high - low)

        ticks = [low + i * (high - low) / 4 for i in range(5)]
        precision = next((p for p in range(5, 17) if len({fmt(x, p) for x in ticks}) == 5), 16)
        for i, t in enumerate(ticks):
            x = left + i * (right - left) / 4
            out.extend(
                [
                    line(x, 84, x, height - 49, "#dde6e6"),
                    txt(x, height - 22, fmt(t, precision), "#536773", "middle", 12),
                ]
            )
    for i, g in enumerate(gs):
        color = [TEAL, BLUE, "#854994", "#986e21"][i % 4]
        y = 87 + i * 93
        info = ep["summary"][g]
        out.extend(
            [
                txt(22, y + 25, short(g, 19), color, size=16, bold=700),
                txt(22, y + 47, "n = " + str(info["n"]), "#5c7179"),
                line(22, y + 73, 935, y + 73, "#d8e2e3"),
            ]
        )
        if not members[g]:
            out.append(txt(226, y + 30, "没有可用单位", RED))
            continue
        bins = Counter()
        for u in sorted(members[g], key=lambda u: u["value"]):
            x = xpos(u["value"])
            b = round((x - left) / 9)
            dy = (0, -1, 1, -2, 2)[bins[b] % 5] * 7.5
            bins[b] += 1
            cy = y + 17 + dy
            fill = RED if u["outlier"] else color
            alpha = 0.85 if len(members[g]) < 65 else 0.45
            detail = clean(
                canonical(u["id"])
                + " · "
                + fmt(u["value"], 8)
                + " · "
                + str(u["n_readings"])
                + " readings"
            )
            out.append(
                f'<circle cx="{x:.3f}" cy="{cy:g}" r="3.9" fill="{fill}" opacity="{alpha}"><title>{detail}</title></circle>'
            )
        if ep["blocks"]:
            continue
        value = info["median" if rank else "mean"]
        limits = [info["q1"], info["q3"]] if rank else info["mean_ci"]
        v = y + 52
        if limits:
            x_low, x_high = map(xpos, limits)
            out.extend(
                [
                    line(x_low, v, x_high, v, INK, 3),
                    line(x_low, v - 5, x_low, v + 5, INK, 2),
                    line(x_high, v - 5, x_high, v + 5, INK, 2),
                ]
            )
        x = xpos(value)
        out.append(f'<rect x="{x - 5:.3f}" y="{v - 5}" width="10" height="10" fill="{INK}" rx="2"/>')
        out.append(txt(935, v + 4, fmt(value, 5), INK, "end", 12, 700))
    return "".join(out) + "</g></svg>"


REASONS = {
    "used": "进入分析",
    "outside_filter": "不在指定范围",
    "missing_record_key": "缺记录键",
    "missing_unit_key": "缺独立单位标识",
    "missing_group": "缺分组",
    "undeclared_group": "有未声明的组",
    "missing_value": "缺失值",
    "not_numeric": "非数值",
    "unsupported_magnitude": "超出数值精度范围",
    "export_locator_not_compared": "判重已忽略声明的导出行号，原值见快照",
    "unknown_unit": "计量单位待核实",
    "outside_bounds": "超出预定物理界限",
    "confirmed_copy": "整条记录副本",
    "duplicate_key_unresolved": "重复记录待核实",
    "conflicting_record_key": "同一记录键存在矛盾",
    "unresolved_replicates": "同单位重复读数待处理",
    "unmatched_pair": "未成对",
    "no_units": "无可用单位",
    "small_sample": "样本少，区间依赖分布假设",
    "zero_variation": "未观察到变异",
    "inspect_flagged_units": "核对围栏外观测，保留在分析中",
    "shapiro_below_0.05": "正态模型存疑",
    "shape_unassessed": "无法评估分布形态",
    "unequal_spread": "组内离散程度有差异",
    "replicate_policy_required": "请先确定如何汇总同一单位的技术重复",
    "replicate_identity_unchecked": "没有单条读数编号，需核实重复读数身份",
    "identical_values_kept_without_record_key": "存在全行相同的读数，缺少记录键，保留并待核",
    "missingness_needs_review": "存在缺失，需核实是否与结局有关",
    "out_of_range_excluded": "已按预设物理界限排除，需核实判据",
    "incomplete_pairs_excluded": "未成对的单位已排除",
    "excess_loss": "本组损失超过设定阈值",
    "excess_loss_overall": "总体损失超过阈值",
    "empty_group": "组内无可用单位",
    "unit_in_multiple_independent_groups": "同一单位出现在多个独立组",
    "no_eligible_records": "没有符合条件的记录",
    "review_endpoint": "先解决数据问题",
    "need_two_per_group": "每组至少需要两个独立单位",
    "constant_group": "组内方差为零",
    "constant_differences": "配对差无变异",
    "all_values_tied": "所有取值相同",
    "rank_small_sample": "小样本秩推断与重采样区间须谨慎",
    "need_four_complete_units": "相关分析至少需要四个完整单位",
    "constant_field": "变量无变异",
    "excess_joint_loss": "两个变量共同可用的单位过少",
    "insufficient_non_tied_pairs": "非平局配对过少",
    "review_endpoint_before_correlation": "先核对相关变量的数据问题",
    "unstable_pearson": "数值不稳定，暂停相关分析",
    "too_many_degenerate_draws": "有效重抽次数不足，区间待核",
    "degenerate_bootstrap": "自助法区间退化，区间待核",
    "near_perfect_dependence_check_derivation": "近乎完全相关，需核对变量派生关系",
}


def explain(k):
    key, sep, rest = k.partition(":")
    return REASONS.get(key, key) + (" · " + rest if sep else "")


def interpretation(r, unit, level):
    if "block" in r:
        return "暂缓比较。" + explain(r["block"]) + "。"
    a, b = r["A"], r["B"]
    if r["test"] in {"Welch t", "paired t"}:
        effect = f"{b} 减 {a} 的均值差"
        scale = " " + unit
        meaning = "两组的总体均值差异"
    elif r["test"] == "exact paired sign":
        effect = f"排除相等对后，{b} 高于 {a} 的配对比例"
        scale = ""
        meaning = "非平局配对中两个方向的概率差异"
    else:
        effect = f"{b} 相对 {a} 的 Cliff δ"
        scale = ""
        meaning = "两组分布差异"
    note = f"{effect}估计为 {fmt(r['estimate'])}{scale}。"
    if r["ci"] is not None:
        note += f"{level * 100:g}% 单项置信区间为 {ci(r['ci'])}{scale}。"
    if "ci_bonferroni" in r:
        note += f"Bonferroni 同时区间为 {ci(r['ci_bonferroni'])}{scale}。"
    if "ci_warning" in r:
        note += explain(r["ci_warning"]) + "。"
    if r["reject"]:
        note += f"在模型假设下，Holm 校正后有证据支持{meaning}。"
    else:
        note += f"Holm 校正后，关于{meaning}的证据不足，不能据此认定等效。"
    if "important" in r:
        note += f"预设实际意义界值为 ±{fmt(r['important'])} {unit}。"
        note += {
            "above_margin": "整个区间超过正界值。",
            "below_negative_margin": "整个区间低于负界值。",
            "inside_margins": "区间位于界内，正式等效判断仍需预设等效检验。",
            "unresolved": "区间跨越实际意义界值，实际影响仍不确定。",
        }[r["practical"]]
    return note


def table(columns, body):
    parts = ['<div class="scroll"><table><thead><tr>']
    parts.extend(f"<th>{clean(x)}</th>" for x in columns)
    parts.append("</tr></thead><tbody>")
    for values in body:
        parts.append("<tr>" + "".join(f"<td>{clean(value)}</td>" for value in values) + "</tr>")
    return "".join(parts) + "</tbody></table></div>"


def notices(seq, style):
    if not seq:
        return ""
    return (
        '<div class="'
        + style
        + '">'
        + "".join("<div>• " + clean(explain(x)) + "</div>" for x in seq)
        + "</div>"
    )


def detail(ep, index, data, fig):
    level = data["confidence"]
    parts = [
        "<section>",
        f"<small>变量 {index:02d}  /  {clean(ep['field'])}</small>",
        f"<h2>{clean(ep['label'])} · {clean(ep['unit'])}</h2>",
        notices(ep["blocks"], "stop"),
    ]
    if len(ep["groups"]) == 2:
        for r in ep["contrasts"]:
            parts.append('<p class="lede">' + clean(interpretation(r, ep["unit"], level)) + "</p>")
    o = ep.get("omnibus")
    if o and "p" in o:
        parts.append(
            "<p>"
            + clean(
                f"整体检验 {o['test']}，统计量 {fmt(o['statistic'])}，Holm p = {pv(o['p_holm'])}。"
                + (
                    "有证据支持至少一组存在差异。"
                    if o["reject"]
                    else "证据不足以判定总体存在组间差异。"
                )
            )
            + "</p>"
        )
    if o and "block" in o:
        parts.append(notices([o["block"]], "stop"))
    inline = fig.replace('id="title"', f'id="title{index}"').replace('id="desc"', f'id="desc{index}"')
    inline = inline.replace(
        'aria-labelledby="title desc"', f'aria-labelledby="title{index} desc{index}"'
    )
    parts.append(
        '<figure><div class="scroll">' + inline + "</div>"
        f'<figcaption><a href="figure-{index:02d}.svg">打开矢量图</a>'
        " · 取值相近的点采用纵向错位，密集处可能重叠。悬停可查单位编号。</figcaption></figure>"
    )
    parts.append("<h3>独立单位层面的描述统计</h3>")
    fields = ["n", "mean", "sd", "median", "q1", "q3", "min", "max", "outside_fences"]
    parts.append(
        table(
            ["组别", "n", "均值", "SD", "中位数", "Q1", "Q3", "最小", "最大", "围栏外"],
            ([g] + [fmt(info.get(k)) for k in fields] for g, info in ep["summary"].items()),
        )
    )
    if ep["contrasts"]:
        parts.append("<h3>预设比较</h3>")
        records = []
        for r in ep["contrasts"]:
            records.append(
                [
                    r["A"],
                    r["B"],
                    r.get("test", explain(r.get("block", ""))),
                    fmt(r.get("statistic")),
                    fmt(r.get("df")),
                    pv(r.get("p")),
                    pv(r.get("p_holm")),
                    fmt(r.get("estimate")),
                    ci(r.get("ci")),
                ]
            )
        parts.append(
            table(["A", "B", "方法", "统计量", "df", "原始 p", "Holm p", "估计", "单项区间"], records)
        )
        if len(ep["contrasts"]) > 1:
            parts.append("<details><summary>逐对解释及同时区间</summary>")
            for r in ep["contrasts"]:
                parts.append("<p>" + clean(interpretation(r, ep["unit"], level)) + "</p>")
            parts.append("</details>")
    parts.append(
        "<h3>读数去向与损失</h3><p>"
        + clean("  ·  ".join(f"{explain(k)} {v}" for k, v in ep["counts"].items()))
        + "</p>"
    )
    parts.append(
        table(
            ["组别", "范围内读数", "进入分析", "预计单位", "保留单位", "单位损失"],
            (
                [
                    g,
                    n["rows"],
                    n["used_rows"],
                    n["expected_units"],
                    n["included_units"],
                    f"{n['unit_loss']:.1%}",
                ]
                for g, n in ep["loss_by_group"].items()
            ),
        )
    )
    parts.append(notices(ep["warnings"], "warn"))
    parts.append("<details><summary>分布诊断与效应量</summary>")
    from json import dumps

    record = dict(
        normality={g: v.get("normality") for g, v in ep["summary"].items()},
        **ep["diagnostics"],
        omnibus=o,
        contrasts=ep["contrasts"],
    )
    parts.append(
        "<pre>"
        + clean_preserve(dumps(record, ensure_ascii=False, indent=2, allow_nan=False))
        + "</pre>"
    )
    return "".join(parts) + "</details></section>"


def clean_preserve(text):
    return "\n".join(clean(x) for x in text.splitlines())


STYLE = """
*{box-sizing:border-box}
body{background:#f1f5f4;color:#132f37;margin:0;font:16px/1.68 system-ui,'Microsoft YaHei',sans-serif}
main{width:min(1040px,100%);padding:30px 20px;margin:auto}
header,section,footer{background:white;padding:28px 34px;margin-bottom:18px;border:1px solid #dae4e2;border-radius:12px}
header{color:white;background:#0f3540;border:none;border-top:6px solid #39d3ad}
header small{color:#87e3cd}
header p,header span{color:#cfdfdf}
small{font-weight:700;letter-spacing:.09em;color:#056c5d;overflow-wrap:anywhere}
h1,h2,h3,p{overflow-wrap:anywhere}
h1{margin:.45em 0 .15em;line-height:1.25;font-size:clamp(25px,3vw,36px)}
h2{margin:.3em 0 .6em;font-size:24px}
h3{font-size:16px;margin:24px 0 8px}
header p{margin:0}
.stats{display:flex;flex-wrap:wrap;gap:8px;margin:22px 0 16px}
.stats div{flex:1;min-width:110px;border-left:2px solid #3c6771;padding:0 15px}
.stats b{display:block;font-size:30px;line-height:1.3;font-variant-numeric:tabular-nums}
.stats span{font-size:13px}
.lede{background:#ecf7f3;border-left:4px solid #087562;padding:13px 18px;line-height:1.85}
.warn,.stop{background:#fff5df;color:#664209;padding:12px 16px;border-radius:7px;font-size:14px;margin-top:12px;overflow-wrap:anywhere}
.stop{color:#942f1b;background:#ffefeb}
.scroll,pre{overflow:auto}
table{border-collapse:collapse;font-size:14px;width:100%;white-space:nowrap;font-variant-numeric:tabular-nums}
th,td{text-align:right;border-bottom:1px solid #dce5e6;padding:9px 11px}
th{background:#eff4f5;color:#365964}
td:first-child,th:first-child{text-align:left}
a,summary{color:#01665b;font-weight:600;text-underline-offset:3px}
summary{cursor:pointer}
details{padding:12px 0 0;font-size:14px}
pre{padding:12px;background:#f6f8f8}
figure{margin:12px 0}
svg{width:100%;display:block;height:auto}
figcaption{font-size:13px}
footer{font-size:14px;color:#365964;overflow-wrap:anywhere}
nav{display:flex;gap:15px;flex-wrap:wrap}
@media(max-width:630px){main{padding:10px}header,section,footer{padding:16px}.stats div{min-width:38%}svg{min-width:750px}}
@media print{body{background:white}main{width:100%;padding:0}header,section,footer{border:none;margin:0;padding:8px}header,header p,header span,header small{color:#142c36;background:white}
.scroll{overflow:visible}h3,summary,h2{break-after:avoid}table,figure,.lede{break-inside:avoid}td,th{font-size:9px;padding:5px}}
"""


def report(data, figures):
    level = data["confidence"]
    state = "存在待核项，部分完成" if data["status"] == "partial" else "已计算，仍需核对研究假设"
    design = "配对" if data["design"] == "paired" else "独立组"
    header = [
        '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width,initial-scale=1">',
        '<meta http-equiv="Content-Security-Policy" content="default-src &#39;none&#39;; style-src &#39;unsafe-inline&#39;; base-uri &#39;none&#39;; form-action &#39;none&#39;">',
        "<title>独立单位核对 · "
        + clean(data["case_id"])
        + "</title><style>"
        + STYLE
        + "</style></head><body><main>",
        "<header><small>MEASURE LEDGER &nbsp; / &nbsp; UNIT OF ANALYSIS</small>",
        f'<h1>{clean(data["case_id"])}</h1><p>{design} · {state}</p><div class="stats">',
    ]
    endpoints = data["outcomes"]
    first = endpoints[0]
    units = sum(x["n"] for x in first["summary"].values()) // (2 if design == "配对" else 1)
    labels = [
        "来源记录",
        "进入分析的读数",
        "完整配对" if design == "配对" else "独立单位",
        "预设置信水平",
    ]
    numbers = [data["source"]["count"], first["counts"].get("used", 0), units, f"{100 * level:g}%"]
    for label, value in zip(labels, numbers, strict=True):
        header.append(f"<div><b>{value}</b><span>{label}</span></div>")
    header.append(
        "</div><p>以上计数对应首个变量 "
        + clean(first["label"])
        + "。"
        + clean(data["basis"])
        + "</p></header>"
    )
    for index, ep in enumerate(endpoints, 1):
        header.append(detail(ep, index, data, figures[index - 1]))
    if data["correlations"]:
        header.append("<section><h2>同组配对观测的相关性</h2>")
        header.append(
            table(
                ["组别", "X", "Y", "方法", "n", "相关系数", "单项区间", "原始 p", "Holm p"],
                (
                    [
                        r["group"],
                        r["x"],
                        r["y"],
                        r.get("test", explain(r.get("block", ""))),
                        r.get("n", "—"),
                        fmt(r.get("estimate")),
                        ci(r.get("ci")),
                        pv(r.get("p")),
                        pv(r.get("p_holm")),
                    ]
                    for r in data["correlations"]
                ),
            )
        )
        header.append("<p>检查离群点、非线性与变量派生关系。相关性不能单独支持因果解释。</p>")
        header.append(
            notices([x["ci_warning"] for x in data["correlations"] if "ci_warning" in x], "warn")
        )
        header.append("</section>")
    src = data["source"]
    header.append(
        "<footer><h3>复核依据</h3><p>置信区间描述参数估计的不确定性。组内区间不能替代差值区间。组间比较、整体检验和相关分析分作三个检验族，各自用 Holm 校正。重抽区间为近似值。请结合分布形态和缺失原因审查适用性，避免据此推断因果。</p>"
    )
    header.append("<p>" + clean(src["file"]) + " · SHA-256 " + clean(src["sha256"]) + "</p><nav>")
    for file, title in [
        ("analysis.json", "完整结果"),
        ("decisions.csv", "逐行去向"),
        ("units.csv", "单位汇总"),
        ("clean.csv", "分析用表"),
        ("plan.json", "分析计划"),
        ("manifest.json", "环境与文件校验"),
    ]:
        header.append(f'<a href="{file}">{title}</a>')
    header.append(
        "</nav><p>本地报告可能包含原始标识信息。分享前先核对数据授权。</p></footer></main></body></html>"
    )
    return "".join(header)
