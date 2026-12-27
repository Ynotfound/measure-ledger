# 从转录故障到交付文件

表格上的 `13*` 暂时无法解析。在另一张表中，同一测量写作 `12`，原来是这组唯一能通过检查的值。若表注证实星号只是引用标记，去掉星号后 12 和 13 冲突，**原先保留的 12 也要退出可用集**。这就是修复后要按原始来源重新判重的原因。

## 选择适用范围

- 需要全量来源台账、对照修复前后的去向，或核对换成指定格式后的 JSON 时，使用此入口。没有待修复的原格就省略 `--repairs`。
- 一条原记录对应一个数值，使用 [long 规则](rules.md)。每行对应多个单值，或有多表需要同时处理，使用 [wide 计划](wide.md)。两种模式都要求每张表有固定字段集，支持 CSV、TSV 和 UTF-8 JSON 平铺对象数组。逗号、小数点和千分位规则仍须按指标声明。所有数据在内存中处理。
- 内置清洗仅适用于工单允许的处置。脚注有科学含义、错误编码无法逆转、优先级另有规定、需拆分复合格或保留每个副本数值时，按[映射指南](mapping.md)实现实际口径。不要因默认检查要求列名或类型就改动交付契约。

## 运行自造示例

以下命令在 Skill 目录运行，需要 Python 3.10+。输出目录必须尚不存在。实际工作替换示例输入和全部规则。

```sh
python3 -B scripts/demo_transcript.py sample
python3 -B scripts/transcript.py check long assets/notice.rules.json sample/reference main=assets/notice.csv --repairs assets/notice.repairs.json
python3 -B scripts/delivery.py sample/reference/cells.json sample/example.json assets/notice.delivery.json
```

`sample/example.json` 是自造公告改写成一种示例交付格式后的文件。示例检查将得到 `matches=true` 和 12 条记录。脚本还在内存中测试六种独立损坏，不改写示例结果。只想看摘要时省略第一个命令的 `sample`，示例会使用临时目录。

直接处理自己的表时用 `run`。下面演示两种输入。

```sh
python3 -B scripts/transcript.py run long assets/notice.rules.json audit-a main=assets/notice.csv --repairs assets/notice.repairs.json
python3 -B scripts/transcript.py run wide assets/wide.plan.json audit-b bulletin=assets/bulletin.csv supplement=assets/supplement.json
```

把 `run` 改成 `check`，传入相同参数，即可对照独立保存的原表和规则重放。校验调用安装位置的脚本。代码版本不一致也会报错，复核时需保留可信原版。读取失败、目录已存在、命中数不对、文件有增删或内容变化都以非零码退出。

## 用书面证据限制修复

先核对原件、导入说明、字典和工单。只有来源能明确决定如何恢复，且工单允许时，才将规则写入 [JSON 数组](../assets/notice.repairs.json)。只想检查导出时不需要写任何修复规则。

```json
{
  "id": "asterisk",
  "table": "main",
  "field": "reading",
  "where": {"cell": "B:04", "reading": "13*"},
  "expect": 1,
  "undo": {"note": "*"},
  "basis": "Synthetic copy margin B:04. The asterisk is a cross-reference."
}
```

- 每条有唯一 `id` 和可复查的 `basis`。长表的 `table` 固定为 `main`，宽表按原计划指定。只能改测量格或只用于绑定单位的原列。不能改编号、质控码、分组键。
- `where` 用至少一个原始字段按文本精确匹配，所有条件同时成立才计入 `expect`。空格保留，JSON 数值按原数字串参与匹配。命中数必须与工单范围一致并大于零。规则都读未改的原格，禁止在同一格叠加操作。
- `undo` 只有一个操作。用 `{"note":"†"}` 去掉明确的测量尾注，支持 1 到 3 个 †、‡、* 或方括号内 1 到 3 位数字。用 `{"utf8_as":"cp1252"}` 逆转一次错读，允许 cp1252、latin-1、gb18030，须可严格往返。用 `{"entity":"&lt;"}` 还原一次指定的转义符，限脚本 `ENTITIES` 中列出的符号。不会把小于号后的检出限当作测量值。
- 不能新填数、修剪单位或任意替换。含替换字符、空白、无法恢复、动作无效或规则重复的格会中止处理。可逆只能证明操作有逆过程，仍需人工确认来源。原始哨兵和还原后的哨兵都须按字典声明，负号与破折号要分开。

## 看哪份结果

| 文件 | 使用方式 |
| --- | --- |
| `inputs/`、`manifest.json` | 原字节与文件索引，定位原件和核对版本 |
| `changes.json`、`repairs.json` | 每次物理改动的原格、位置、动作、前后内容和证据，以及完整规则 |
| `cells.json` | 每个测量位置一条。按表、原行、计划中的测量顺序列出。用 `cell` 唯一定位，原行号 `record` 从 1 开始，指针的行下标从 0 开始。原文在 `raw`、`raw_metric`、`raw_unit`，恢复后进入数值解析的内容在 `input` |
| `audit/clean.json`、`audit/ledger.jsonl` | 可用集和恢复后的规范化日志。通过 `cells.json` 的 `row` 对应日志序号。这里的 `audit/source.json` 是整理后的长表，原始文件见 `inputs/` |
| `baseline.json`、`audit/report.json`、`audit/groups.json` | 修复前后报告和修复后的组成员。问题事件可重叠，最终状态互斥。重复组数、冲突组数与涉及的观测数分开 |
| `columns.json` | 宽表模式下按原测量列列出分母和事件 |
| `impact.json` | `physical_repairs` 统计改过的实际格子。引用这些格的观测记为 `direct`。其余观测在状态、规范值、单位、代表、缺失原因或问题码变化时记为 `indirect`。一个单位格可能影响多个观测。只改变组序号不算处置变化 |

`value` 是按规则显示的文本，`exact` 是未舍入的有理数文本，仅 `keep` 允许这两项非空。`unit` 给出已知目标单位，不能凭此认定该行有效。`prior` 给出修复前的去向。`representative` 指向实际代表，冲突没有代表。涉及排除项时还可回看日志的换算和质控依据。先检查 `has_usable_values`，全表被隔离时须说明不能直接分析。

## 最后读回实际交付

按本次契约写好输出，再按[独立映射](../assets/notice.delivery.json)检查。输入为已重放的 `cells.json`、实际结果 JSON、映射 JSON。检查器不写入三者。退出码 0 表示所映射的内容一致，1 表示有差异，2 表示材料或结构不适合此次检查。

- `rows` 是由结果根到待查数组的 JSON Pointer，根数组用空串。字段路径相对单个对象。斜杠写成 `~1`，波浪号写成 `~0`。不能直接检查 CSV、路径引用或自由文本，需先回读所指文件并保留适配代码。
- `take` 选 `all` 全量或 `kept` 仅保留值。`id` 选 `cell` 或 `source_id`，须在所选范围唯一非空。长表的原 ID 按源文本保留，宽表的 ID 是原格指针。交付要求保持顺序时设置 `ordered` 为 true。
- `fields` 左边是台账字段路径，右边是交付行字段路径。至少映射 ID、`/value` 和 `/unit`，全量还须映射 `/state`。额外映射口径、原值、问题码和实际要求的其它维度。可用 `states` 一一翻译状态。空值必须显式为 null，未提供字段会报错。
- `value_type` 默认为 `text`，逐字对照显示值。选 `number` 时，按十进制数精确比较，不把布尔值当整数。数值相同但尾零不同会通过数值模式，要求保留格式时另核对原串。
- `counts` 的路径从交付 JSON 根开始。`observations` 是全部测量位置，`delivered` 是实际行数。六种状态按**全部观测**分别计数。差异按类型累计，最多列出 25 个带位置的示例，`position` 从零开始。
- 这一步只检查明确映射的内容。真实工单的规则依据、附件、单位定义、未映射的字段及额外业务要求仍需另外核验。不要从最终表反推一份“参考答案”再验它自己。
