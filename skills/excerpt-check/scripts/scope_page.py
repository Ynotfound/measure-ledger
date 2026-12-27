"""Generate a read-only, script-free review page from a freshly compared pair of plans."""
from __future__ import annotations

from html import escape
import json

CSS = """
:root{--ink:#142c3b;--teal:#01685c;--sub:#485b68;--line:#dadddb;--warn:#8c330e;color-scheme:light}
*{box-sizing:border-box}body{margin:0;background:#f3f4f0;color:var(--ink);font:16px/1.62 system-ui,
"Microsoft YaHei",sans-serif}main{max-width:1152px;padding:36px 28px 50px;margin:auto}
header{border-bottom:2px solid var(--ink);padding-bottom:18px}h1,h2,p{margin:0}
h1{font-size:clamp(27px,4.2vw,46px);letter-spacing:-.035em;line-height:1.25;margin:9px 0 12px}
h2{font-size:21px;margin:0 0 12px}p,footer{color:var(--sub);overflow-wrap:anywhere}
code,.num,th,td{font-variant-numeric:tabular-nums}
code{font-size:.96em;white-space:pre-wrap;overflow-wrap:anywhere}bdi{unicode-bidi:isolate}
.brand{font:bold 12px/1.5 ui-monospace,monospace;letter-spacing:.12em;color:var(--teal)}
section{min-width:0;background:#fff;border:1px solid var(--line);padding:22px;margin-top:20px;border-radius:10px}
.cards,.pair{display:grid;gap:16px;grid-template-columns:repeat(3,minmax(0,1fr))}
.cards section{border-top:3px solid var(--teal)}.pair{grid-template-columns:1.1fr 1fr}
.num{font-size:32px;font-weight:720;line-height:1.3;margin:7px 0}
.small,footer{font-size:14px}.box{overflow:auto}
table{border-collapse:collapse;width:100%;font-size:14px}
td,th{padding:10px;text-align:left;overflow-wrap:anywhere;vertical-align:top;border-bottom:1px solid var(--line)}
th{background:#f3f7f6;color:#344d5f;font-weight:640}
tbody tr:last-child td{border-bottom:none}.attention,.problem{color:var(--warn)}
.attention{background:#fff2de}.stable{color:var(--teal);background:#e3f4ef}
.grid{min-width:315px}.grid td,.grid th{text-align:center}.grid td:nth-child(1){text-align:left}
strong{font-weight:680}ul{padding-left:21px;margin:8px 0 0}li{margin:4px 0;overflow-wrap:anywhere}
.details{min-width:770px;table-layout:fixed}.details th:first-child{width:19%}
.details th:nth-child(4){width:15%}.details th:last-child{width:30%}
.dim,.note{font-size:13px;display:block;color:var(--sub)}.note{margin-top:12px}
footer{margin-top:22px}.problem{border-left:4px solid var(--warn)}
@media(max-width:750px){main{padding:24px 14px}.cards,.pair{display:block}section{padding:16px;margin-top:13px}
.cards section{display:grid;grid-template-columns:1fr auto;align-items:center;gap:4px}
.cards .small{grid-column:1/-1}th,td{padding:8px}.num{margin:0;font-size:25px}}
@media print{body{background:white}main{padding:0;max-width:none}.cards,.pair{display:block}
section{break-inside:avoid}.box{overflow:visible}.details{min-width:0;font-size:10pt}
.details tr{break-inside:avoid}thead{display:table-header-group}}
"""
NAMES = {"keep": "保留", "copy": "副本", "review": "待核"}
TAGS = {"row_interpretation": "行内解读变化", "peers_changed": "同组对象变化",
        "decision_without_local_edit": "本行解读没变，决定变了", "removed_from_selection": "移出保留表",
        "added_to_selection": "进入保留表", "retained_reading_changed": "保留值或显示方式变化",
        "new_copy_link_without_source_match": "新关联缺独立原文匹配"}
PROBLEMS = {"duplicate_location": "位置重复", "id_mismatch": "编号不符",
            "excluded_copy": "混入副本", "excluded_review": "混入待核", "unknown_location": "出处不存在"}


def safe(value, limit=130):
    s = str(value)
    visible = s if len(s) <= limit else s[:limit] + "…"
    return "<bdi>" + escape(visible) + "</bdi>"


def state(v):
    ident = v["id"]
    label = NAMES[v["status"]]
    if v["status"] == "copy":
        label += " → " + safe(v["representative"])
    return (f'<strong>{label}</strong><span class="dim">'
            + ("暂无编号" if ident is None else safe(ident)) + "</span>")


def layout(title, body, note=""):
    return (f"<section><h2>{title}</h2>{body}"
            + (f'<p class="note">{note}</p>' if note else "") + "</section>")


def table(cols, records, style):
    heads = "".join(f'<th scope="col">{title}</th>' for title in cols)
    return (f'<div class="box" tabindex="0"><table class="{style}"><thead><tr>{heads}</tr></thead>'
            f"<tbody>{''.join(records)}</tbody></table></div>")


def matrix(data):
    def entries():
        for label, name in NAMES.items():
            out = [f"<td>{name}</td>"]
            for target in NAMES:
                n = data["transitions"].get(label + "->" + target, 0)
                style = ("stable" if label == target else "attention") if n else ""
                out.append(f'<td class="{style}">{n}</td>')
            yield "<tr>" + "".join(out) + "</tr>"
    grid = table(["原来 ↓　现在 →", *NAMES.values()], entries(), "grid")
    return layout("行级去向", grid, "对角线上状态相同的行仍可能换了代表记录。")


def rule_table(data):
    def show(edit):
        def part(key):
            if key not in edit:
                return "∅"
            return safe(json.dumps(edit[key], ensure_ascii=False, sort_keys=True), 90)
        return ("<li><code>" + safe(json.dumps(edit["path"], ensure_ascii=False)) + "</code><br>"
                + part("before") + " → " + part("after") + "</li>")
    items = data["rule_edits"]
    content = "<ul>" + "".join(show(v) for v in items[:6]) + "</ul>" if items else "<p>两份规则相同。</p>"
    note = f"共 {len(items)} 项改动。最多显示前 6 项，完整配置差异见 JSON。"
    return layout("改动的规则", content, note)



def signals(data):
    seen = data["signals"]
    before, after = data["before"], data["after"]

    def card(heading, value, explanation):
        return (f'<section><strong>{heading}</strong><div class="num">{value}</div>'
                + f'<p class="small">{explanation}</p></section>')

    cards = [
        card("受影响的记录", f'{data["affected"]} / {after["rows"]}',
             f'其中 {seen.get("row_interpretation", 0)} 条的本行解读有变化'),
        card("受其他行影响的决定", seen.get("decision_without_local_edit", 0),
             "本行解读未变，状态、代表或异常项有变化"),
        card("保留记录", f'{before["kept"]} → {after["kept"]}',
             f'移出 {seen.get("removed_from_selection", 0)} 条，新增 {seen.get("added_to_selection", 0)} 条'),
    ]
    return '<div class="cards">' + "".join(cards) + "</div>"


def selection(data):
    check = data["selection_check"]
    if check is None:
        return layout("下游导出未核对", "<p>可用 --export 核对新版保留表的文件名、记录序号和编号。</p>")

    def items():
        for m in check["missing"][:12]:
            yield (f'<li>遗漏 <strong>{safe(m["id"])}</strong>　'
                   f'{safe(m["file"])} 第 {m["record"]} 条</li>')
        for bad in check["errors"][:12]:
            kinds = "、".join(PROBLEMS[x] for x in bad["issues"])
            expect = bad["expected_id"]
            tip = ("，预期编号 " + safe(expect)) if "id_mismatch" in bad["issues"] and expect else ""
            yield (f'<li>导出第 {bad["export_record"]} 条　{kinds}　<strong>{safe(bad["id"])}</strong>'
                   f'　{safe(bad["file"])} 第 {bad["record"]} 条{tip}</li>')

    title = "下游导出与保留表的成员一致" if check["ok"] else "下游导出有出入"
    para = (f'<p>{safe(check["file"])} 共 {check["records"]} 条，'
            f'匹配 {check["located"]} 个不同的保留位置。'
            f'遗漏 {len(check["missing"])} 条，异常导出 {len(check["errors"])} 条。</p>')
    note = "每类最多显示 12 条。此处只检验成员与重数，数值、单位与科学含义仍需另行核对。"
    if not check["ok"]:
        para += "<ul>" + "".join(items()) + "</ul>"
    block = layout(title, para, note)
    return block if check["ok"] else block.replace("<section>", '<section class="problem">', 1)


def peers(data):
    def entry(heading, stat):
        return (f'<tr><td>{heading}</td><td>{stat["unchanged"]}</td>'
                f'<td>{stat["lost"]}</td><td>{stat["gained"]}</td></tr>')
    inner = table(["记录对", "保留", "解除", "新增"],
                  [entry("身份键相同", data["identity_pairs"]),
                   entry("同组且非待核", data["accepted_pairs"])], "grid")
    note = "每对不同记录只算一次。第一行含已成组的待核记录，第二行仅计组内保留和副本。"
    return layout("关联的变化", inner, note)


def details(data, limit=120):
    def changes():
        for row in data["details"][:limit]:
            loc = f'{safe(row["file"])}<span class="dim">第 {row["record"]} 条</span>'
            p, q = row["peers"], row["accepted_peers"]
            pairs = (f'−{p["lost"]} / +{p["gained"]}'
                     f'<span class="dim">接纳　−{q["lost"]} / +{q["gained"]}</span>')
            causes = "、".join(TAGS[t] for t in row["signals"])
            yield ("<tr><td>" + loc + "</td><td>" + state(row["before"]) + "</td><td>"
                   + state(row["after"]) + "</td><td>" + pairs + "</td><td>" + causes + "</td></tr>")
    rows = data["affected"]
    if not rows:
        return layout("逐条变化", "<p>未发现解读、处理决定或同组关系的变化。</p>")
    inner = table(["原始位置", "原来", "现在", "同组变动", "提示"], changes(), "details")
    note = (f"按文件与记录序号列出 {min(rows, limit)} / {rows} 条。"
            "同组变动列先列身份键，再列非待核的关联。每个变化的记录对会出现在两端。")
    return layout("逐条变化", inner, note)


def sensitivity(data):
    info = data["key_check"]
    checks = info["omit_one"]
    differing = info["varying_unmapped"]
    if info["omission_skipped"]:
        body = "<p>实验条件超过 32 个，未运行逐项省略检查。</p>"
    else:
        def entries():
            for t in checks:
                nums = "".join(f"<td>{t[k]}</td>" for k in ("rows_at_risk", "pairs", "equal", "hidden", "visible"))
                yield "<tr><td>" + safe(t["field"]) + "</td>" + nums + "</tr>"
        body = table(["省略条件", "涉及行", "同键对", "等值", "舍入后相同", "显示不同"], entries(), "grid")
        examples = []
        for t in checks:
            for code, note in [("equal", "数值相同"), ("hidden", "显示相同，精确值不同")]:
                if code not in t["examples"]:
                    continue
                left, right = (safe(m["id"]) for m in t["examples"][code])
                examples.append(f'<li>若省掉 {safe(t["field"])}，{left} 和 {right} 会同键。{note}。</li>')
        if examples:
            body += "<ul>" + "".join(examples[:6]) + "</ul>"
    if differing:
        def item(note):
            names = "、".join(safe(k) for k in list(note["columns"])[:5])
            return f'<li>代表编号 {safe(note["representative"])}　{names}</li>'
        body += (f'<p>另有 {len(differing)} 组已接纳的记录在同名未映射列上取值不同。'
                 '请检查是否漏掉了实验条件。</p><ul>'
                 + "".join(item(d) for d in differing[:6]) + "</ul>")
    return layout("省掉一个条件会怎样", body,
                  "仅在新版保留行上试算。等值按精确值判定，舍入后相同仅计精确值不同的记录对。"
                  "列出最多 6 对例子。未出现同键也不能证明该列多余。未映射列差异最多显示 6 组，每组 5 列。")


def render(data):
    before, after = data["before"], data["after"]
    badge = "EXCERPT CHECK　/　RULE REVIEW"
    header = (f'<header><div class="brand">{badge}</div><h1>清洗规则改动核对</h1>'
              f'<p>{safe(after["case_id"])}　·　{safe(before["plan"])} → {safe(after["plan"])}</p>'
              '</header>')
    warning = (f'<p>新版共 {after["rows"]} 条，{after["copies"]} 条副本，{after["review"]} 条待核。'
               f'保留记录中有独立原文匹配的共 {after["source_backed"]} 条。'
               '别名的科学含义和实验条件仍需查阅原文。</p>')
    policy = "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'"
    return ('<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
            f'<meta http-equiv="Content-Security-Policy" content="{policy}">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>清洗规则改动核对</title><style>{CSS}</style></head><body><main>'
            + header + signals(data) + selection(data)
            + '<div class="pair">' + matrix(data) + peers(data) + '</div>'
            + rule_table(data) + sensitivity(data) + details(data)
            + '<footer>' + warning + '<p>长文本节选显示。完整差异及文件摘要见配套 JSON。'
            '此页包含记录编号与部分规则内容，请按原材料的权限保管。</p></footer>'
            '</main></body></html>\n').encode("utf-8")
