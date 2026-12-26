"""Render a no-script review page. All source fragments are plain, escaped text."""
from html import escape

LABELS = {"review": "待核对", "copy": "重复摘录", "keep": "保留"}
SOURCE = {"locator_only": "只有定位", "matched": "原文一致", "mismatch": "原文有异",
          "not_compared": "未能比对", "source_problem": "原文不可核对",
          "context_mismatch": "条件不同", "unlinked": "定位不完整"}
HINT = {
    "E01": "检查原文文件、行号和两侧文字",
    "E02": "请核实实验条件与原文位置",
    "E03": "重新核对正负号、数值和不等号",
    "F01": "核实每个字段来自哪一列",
    "F02": "核实缺失原因，保留空值",
    "F03": "为每次摘录指定唯一 ID",
    "A01": "核实指标和别名表",
    "N01": "核实小数点与分位格式",
    "N02": "核实范围顺序或不确定度",
    "U01": "核实单位拼写和换算表",
    "U02": "确认原始取值及目标单位的上下限",
    "D02": "比较同一位置的各条摘录，勿用舍入结果决定",
}

CSS = """
*{box-sizing:border-box}
:root{font:16px/1.65 system-ui,'Microsoft YaHei',sans-serif;color:#183341;background:#f5f7f8}
body{margin:0}
main{margin:auto;max-width:1040px;padding:30px clamp(14px,4vw,46px) 80px}
header{border-top:4px solid #17415b;padding:24px 0 10px}
small,.light{color:#486375}small{letter-spacing:.04em}
h1,h2,h3,p{margin:0}h1{font-size:clamp(26px,5vw,40px);line-height:1.35;margin:5px 0}
h2{font-size:22px;margin:34px 0 10px}h3{font-size:16px}
a{color:#075e82;text-underline-offset:3px}a:focus{outline:3px solid #146d72}
nav{display:flex;flex-wrap:wrap;gap:8px;margin:18px 0 4px}
nav a{border:1px solid #cedae1;border-radius:8px;background:white;padding:9px 15px;text-decoration:none}
b{font-weight:650}nav b{font-size:22px;font-variant-numeric:tabular-nums;margin-right:6px}
.review{color:#934414}.keep{color:#006759}.copy{color:#4a568f}
.stack{display:flex;height:6px;border-radius:4px;overflow:hidden;margin:14px 0}
article{background:white;border:1px solid #d5dfe3;border-radius:10px;margin:10px 0;padding:16px 19px;overflow-wrap:anywhere}
article:target,section:target>h2{outline:3px solid #1b7877;outline-offset:2px}
.row{display:flex;align-items:baseline;justify-content:space-between;gap:6px;flex-wrap:wrap}
.value{font-size:18px;font-variant-numeric:tabular-nums;font-weight:620}
code{font:14px/1.45 ui-monospace,Consolas,monospace;white-space:pre-wrap;overflow-wrap:anywhere}
blockquote{margin:12px 0 5px;padding:10px 14px;background:#f0f5f7;border-left:3px solid #6091a9;white-space:pre-wrap}
mark{background:#ffe3a6;color:#30270e;padding:0 2px}
details{border-top:1px solid #e3eaee;margin-top:12px;padding-top:8px}
summary{cursor:pointer;color:#135774;font-size:14px}dl{margin:4px 0}
dt{font-weight:600}dd{margin:0 0 6px}footer{margin-top:22px}
@media print{main{padding:0}article{break-inside:avoid}nav,footer{display:none}body{background:white}}
"""


def h(s):
    return escape(str(s), quote=True)


def pretty(c):
    if not c:
        return "未换算"
    kind = c["result"]["kind"]
    v = c["result"]["display"]
    if kind == "range":
        body = v["low"] + " – " + v["high"]
    elif kind == "pm":
        body = v["value"] + " ± " + v["delta"]
    elif kind == "point":
        body = v["value"]
    else:
        body = kind + " " + v["bound"]
    return h(body + " " + c["target"])


def quote(ref):
    s = f'<p class="light">{h(ref["file"])} · 第 {ref["line"]} 行</p>'
    if "column" in ref:
        first, last = ref["lines"]
        loc = str(first) if first == last else f"{first}–{last}"
        unit = f'单位列 {h(ref["unit_column"])} = {h(ref["raw_unit"])}' if ref["unit_column"] else "单位取自表头"
        s = (f'<p class="light">{h(ref["file"])} · 第 {loc} 行 · 第 {ref["column_number"]} 列</p>'
             f'<blockquote>{h(ref["row"]["column"])} = {h(ref["row"]["raw"])} · '
             f'{h(ref["column"])}　<mark>{h(ref["excerpt"])}</mark>　{unit}</blockquote>')
        s += "<p>" + " · ".join(h(k) + " " + h(v) for k, v in ref["identity"].items()) + "</p>"
        if "conversion" in ref:
            s += f'<p>原表换算　{pretty(ref["conversion"])}　<code>{h(ref["conversion"]["result"]["exact"])}</code></p>'
    if "text" in ref:
        i, j = ref["span"]
        raw = ref["text"]
        s += ("<blockquote>" + h(raw[:i]) + "<mark>" + h(raw[i:j])
              + "</mark>" + h(raw[j:]) + "</blockquote>")
    if "error" in ref:
        s += "<p>未核实 · " + h(ref["error"]) + "</p>"
    return s


def card(r, group, refs):
    m, src = r["mapped"], r["source"]
    severity = r["status"]
    identity = " · ".join(h(k) + " " + h(v) for k, v in group.get("identity", {}).items())
    codes = r["issues"]
    view = [
        f'<article id="{r["ref"]}"><div class="row">',
        f'<h3>{h(m.get("id", r["ref"]))}　{h(m.get("metric", "未知指标"))}</h3>',
        f'<b class="{severity}">{SOURCE[src["status"]]}</b></div>',
        f'<p class="light">{identity or "请补足定位或条件"}</p>',
        f'<p class="value">{h(m.get("value", "—"))} {h(m.get("unit", ""))} → {pretty(r["conversion"])}</p>',
    ]
    if codes:
        hints = dict.fromkeys(HINT[c.split(".")[0]] for c in codes)
        view.append('<p class="review">' + "。".join(hints) + "。</p>")
        view.append("<code>" + h(" · ".join(codes)) + "</code>")
    if severity == "copy":
        view.append(f'<p>并入 {h(r["representative"])}，原行已保留。</p>')
    if "anchor" in src:
        view.append(quote(refs[src["anchor"]]))
        if src.get("rounding_collision"):
            exact = r["conversion"]["result"]["exact"]
            view.append(f'<p class="review">舍入后相同，精确值不同。摘录换算为 <code>{h(exact)}</code>。</p>')
    if "nearby" in src:
        view.append("<p>同一位置有其他条件下的记录。以下仅供辨认。</p>")
        view.extend(quote(refs[tag]) for tag in src["nearby"][:2])
    members = group.get("members", [])
    if len(members) > 1:
        others = [v for v in members[:7] if v != r["ref"]]
        links = " · ".join(f'<a href="#{v}">{v}</a>' for v in others[:6])
        view.append(f'<p>同一观测另有 {len(members) - 1} 条 · {links}</p>')
    view.append('<details><summary>展开原始字段、计算及规则</summary>')
    view.append(f'<p>{r["ref"]} · {h(r["file"])} · 记录 {r["record"]} · {h(r["numbers"] or "未知格式")}</p>')
    view.append("<dl>" + "".join(f"<dt>{h(k)}</dt><dd><code>{h(v if v is not None else 'null')}</code></dd>"
                                 for k, v in r["raw"].items()) + "</dl>")
    c = r["conversion"]
    if c:
        view.append("<p>换算　<code>" + h(" · ".join(c["formula"].values())) + "</code></p>")
        view.append("<p>精确值　<code>" + h(c["result"]["exact"]) + "</code></p>")
    view.append("<p>适用规则　" + h(" · ".join(r["rules"])) + "</p></details></article>")
    return "".join(view)


def render(result):
    report, items = result["report"], result["ledger"]
    groups = {g["group"]: g for g in result["groups"]}
    n, total, matched = report["rows"], report["kept"], report["source_backed"]
    tally = {"keep": total, "review": report["review"], "copy": report["copies"]}
    labels = {"complete": "逐条核对完毕", "partial": "仍有项目待核", "no_result": "无可用测量"}
    material = "原表或原句" if report.get("source_tables") else "原句"
    page = [
        '<!doctype html><html lang="zh-CN"><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width,initial-scale=1">',
        """<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'">""",
        f'<title>摘录核对 · {h(report["case_id"])}</title><style>{CSS}</style>',
        '<main id="top"><header><small>EXCERPT CHECK　/　摘录核对</small>',
        f'<h1>{h(report["case_id"])}</h1><p>{labels[report["status"]]} · 原始摘录 {n} 条</p>',
        f'<p>保留的 {total} 条测量中，{matched} 条与所给{material}一致，{total - matched} 条只有定位。</p>',
        '<nav aria-label="跳转到分组">',
    ]
    page.extend(f'<a class="{k}" href="#{k}"><b>{tally[k]}</b>{LABELS[k]}</a>' for k in LABELS)
    page.append('</nav><div class="stack" aria-hidden="true">')
    for k, color in zip(LABELS, ("#c65c26", "#747ebb", "#087f70"), strict=True):
        page.append(f'<span style="flex:{tally[k]};background:{color}"></span>')
    page.append('</div><small>按原始摘录计数。均值、范围、误差与不等式须分别处理。'
                '本页含原文，分享前请检查授权。</small></header>')
    if report["empty_tables"] or report["unused_anchors"]:
        page.append(f'<p>空输入表 {len(report["empty_tables"])} 份，未引用的原文定位 '
                    f'{len(report["unused_anchors"])} 处。详见 report.json。</p>')
    if report.get("source_tables") and report["unused_anchors"]:
        page.append('<details><summary>展开前 20 处未引用的原始记录</summary>')
        for tag in report["unused_anchors"][:20]:
            page.append(quote(result["anchors"][tag]))
        page.append('</details>')
    for k in LABELS:
        page.append(f'<section id="{k}"><h2>{LABELS[k]} · {tally[k]}</h2>')
        page.extend(card(r, groups.get(r["group"], {}), result["anchors"])
                    for r in items if r["status"] == k)
        page.append('<a href="#top">回到概览 ↑</a></section>')
    page.append('<footer>摘录与所给文字一致，不能证明原文科学结论正确。'
                '舍入只用于显示。计算请用 measurements.json 中的 exact 值。</footer></main></html>')
    return "\n".join(page) + "\n"
