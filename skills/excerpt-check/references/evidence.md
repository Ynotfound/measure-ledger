# 从引文到交付表

## 原文定位

把授权范围内的文献文本放到计划目录。保留原 PDF 页码、版次、表编号和文本提取方式。`page4.txt` 是自造的单页文本示意。实际文献的多栏排版、跨页表、OCR、上下标和脚注要对照原页。图中估计数值须注明估读方法与范围。

```json
{
  "file": "anchors.json",
  "policy": "if_present"
}
```

上面是计划里的 `evidence` 字段。`anchors.json` 是数组，下面是一项示例。`context` 必须恰好覆盖 `identity` 中的维度，均采用规范名。`line` 从 1 开始。

```json
{
  "paper": "P", "place": "T2.6", "metric": "temperature",
  "context": {"panel": "C", "mode": "shade", "run": "1"},
  "file": "page4.txt", "line": 7,
  "before": "Panel C, shade, run 1 | Surface temperature ",
  "after": " | single read",
  "unit": "°C", "numbers": "point"
}
```

上例在 [第 7 行](../assets/page4.txt#L7) 按前后文字截取 `−4.0 °C`。不需要提供正确答案。匹配以整行两端为准，区间 `[start,end)` 从 0 开始，以 Unicode 码点计。`anchors.json` 输出含文字、区间、原句片段、转换链或读取失败原因。原文数字和单位之间需要一个普通空格。若单位只在表头或脚注，另外保留表头定位，按任务要求人工或脚本复核，并在交付中说明依据。不能将补过单位的句子声称为原文逐字匹配。

- `if_present` 允许没有文字的记录按定位参与清洗，显式标为 `locator_only` 并将总状态设为 `partial`。`required` 将无原文定位条目的观测转入待核。完全省略 `evidence` 相当于全部记录仅有书目定位。
- 同一篇论文、同一位置有定位条目，但上下文或指标不吻合时记 `E02.context_mismatch`。同一文字文件的同一行区间被用作不同观测的证据时，两项都复核。原文文件须与摘录表分开。明确禁止将引文截取为数值的一部分。程序拦截常见的符号和单位切割，不能证明人为选择的边界、页码或论文版本正确。
- 比较时，原句与摘录分别应用各自的数字语法和单位表，再按有理数及类型裁决。`<5 W/m²` 与 `5 W/m²` 类型不同。`20.0(10) °C` 与 `68 ± 1.8 °F` 只有统计口径相同才可归在一起。保留独立上下文键，程序无法从 `±` 推断 SD、SE 或区间类型。
- 每条定位对应一个明确的原始测量。多个来源互有矛盾时分别建项，另列“同结论的候选来源”与裁决依据。原文不全不得把摘录最多的一项自动定为事实。

## 结果目录

| 文件 | 用法 |
| --- | --- |
| `report.html` | 浏览器离线阅读。按待核、副本和保留分组。展开卡片看原始字段、换算和规则号 |
| `report.json` | 分母、输入摘要、异常统计、空表、未用定位及规则目录 |
| `measurements.json` | 每个可用观测一条。`reading.exact` 为有理数字符串，`display` 为舍入后的显示值 |
| `measurements.csv` | 供表格软件导入。值、误差、下端、上端、限值分列。精确列带 `q:` 前缀。名称中易解释为公式的前缀会加单引号。原始文本以 JSON 为准 |
| `review.json` | 回到 `ref` 核对问题码。同一行可有多个原因 |
| `ledger.jsonl` | 全部来源行、表格与 JSONL 的物理行范围（JSON 数组为 null）、字段映射、原始内容、单位公式、原文状态、去向、组别和规则 |
| `changes.jsonl` | 每条摘录的摘要、字段变动名和代表 ID。用 `ref` 查详细前后值 |
| `groups.json` | 观测键、成员、数值是否相异、依据和代表 ID |
| `anchors.json` | 原文核对片段，含来源行和可复核位置。只允许在授权环境内分享 |
| `files.json` | 以上九个文件的 SHA-256。`verify` 重新运行原计划并比较全部十个文件，连同额外文件一起检查 |

原始字节和工作计划请另行保存，摘要只用于识别变化。`verify` 能检查给定输入与交付文件是否一致，不能独立证明二者没有被一起替换。

## 交付表

```sh
python -B scripts/handoff.py plan.json result.json mapping.json
```

将实际输出的字段名写在映射右边。下例针对 `result.json` 中 `data.measurements` 数组。`path` 依次使用精确键名或从 0 开始的整数下标。

```json
{
  "path": ["data", "measurements"], "scope": "keep", "mode": "display",
  "required": ["status", "sources"],
  "columns": {
    "id": "extraction_id", "unit": "target_unit", "kind": "reading_type",
    "key.paper": "paper_id", "key.place": "locator", "evidence": "comparison",
    "value": "estimate", "delta": "spread",
    "low": "lower", "high": "upper", "bound": "threshold"
  }
}
```

脚本按 `case_id` 和提取 ID 对应，顺序无关，要求覆盖选定的所有行。检查声明过的字段、每条测量的全部数字分量和未用数值列的 null。`kind` 为 `point`、`pm`、`range`、`<`、`<=`、`>`、`>=`。`mode` 选 `exact` 时可写精确整数、十进制数或如 `19/20` 的字符串。`display` 按指定精度的数值核对。尾零、排序、自由文字、科学判断及未声明字段仍须另行查验。

`scope` 可改为 `all` 并映射 `status`，检查所有来源行。此时 `status` 使用 `keep`、`copy`、`review`，只有 `keep` 提供规范单位、类型和数值，其余相应字段为 null。可映射 `representative`。若任务规定不同，按契约另写小型适配器并展示映射，保留最终文件和复核记录。无法区分重复 ID 时，先按文件与原行定位，不得凭空给重复项配不同原始 ID。

## 运行反馈

`complete` 表示有保留项且没有待核、只含定位、空表或未使用引文。存在这些情况且仍有保留项时为 `partial`。没有保留项则为 `no_result`。`excerpts.py` 成功写出或复核一致返回 0。输入或文件核对失败返回 2。加 `--strict` 时已有结果但状态未完成返回 3。`handoff.py` 成功返回 0，字段或数据不一致返回 2。命令行错误只在已授权的本地环境查看。
