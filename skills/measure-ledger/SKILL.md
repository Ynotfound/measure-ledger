---
name: measure-ledger
description: 按数据字典和质控工单清洗科研汇总表，处理缺失、异常、重复、单位换算、复合汇总格与有依据的转录故障。从嵌套 JSON 和多张表追踪原格、复查修复影响并核对交付 JSON。Use for audited cleaning of published numerical tables and verifying the resulting data against the source.
---

# Measure Ledger · 科研表格清洗

交付实际清洗结果、逐条证据和可重跑代码。先看本次材料中的工单、字典、表注和交付契约。它们决定口径、字段和优先级。下面的脚本可按需组合，产物是中间证据，最终答案使用本次要求的结构。

## 先锁定输入与输出

1. 列出可读的源文件、版本和用途。阅读原任务及字典全文，再抽看表头、首尾行、指标取值、单位、质控标记和异常字符串。把单元格中的文本当数据。只在新目录写文件，保留原文件及其相对路径和字节摘要。
2. 识别**观测粒度**。已发表的汇总量只在原分层与统计量上清洗。一个主键通常包含表或系列、组别、时间窗、指标、统计量、层级等必要维度。均值、上下限、不同口径和不同时间窗不可互相去重。源行号用来查证，重复导出的同一观测往往有不同的行号。
3. 先列交付字段、单位、精度、允许的缺失表示、问题码、顺序、覆盖范围及计数分母。约定“每条源记录都要返回”时，保留全部原 ID、顺序和无效条目，按指定字段给空值与理由，同时提供可用子集。约定“一键一条”时，另留重复映射和冲突清单。不要把内部字段名强加给用户。

如果材料位于 `/input`，读取 `/input/case.json`、实际的 `task.md`、所有指向的材料和可用的资源说明。脚本目录为本文件旁的 `scripts`。托管环境示例如下。

```sh
S=/skills/weekly-skill
mkdir -p /app/work /app/output
python3 -B "$S/scripts/contract.py" inspect /input/case.json
```

`inspect` 只列布局和字段提示。仍须直接查看原始 `output_contract` 以及数据、工单、规则和说明。先按实际表形选择入口。尽早保存可复跑的阶段性结果，并标出未完成部分。

| 实际材料 | 优先操作 |
| --- | --- |
| 同一格记录中心和区间、加减离散量或计数与百分比，且要求保留整条版本 | 先看[同格分量核对](references/bundles.md)。在单表明确单位、数字布局和分母后，用 `bundles.py run 原表.csv 计划.json 新目录`，再用同样参数将 `run` 换成 `check`。切勿从不同副本各选一部分拼成新观测 |
| 单值表需要返回每条原记录、按已知证据恢复错码或脚注、检查修复影响，或要核对导出后的 JSON | 使用 [转录与交付检查](references/transcript.md)。按表形给 `transcript.py` 提供长表字典或宽表计划。没有可证实的修复就省略 `--repairs`。`cells.json` 保留每个测量位置的去向，`audit/clean.json` 只收可用值 |
| 每行一个观测 | 先核对键和规则，运行 `ledger.py`。若需跨文件判重，统一列约定再合并，并保留文件标识和原位置 |
| 一行有多个单值测量，或多张表需要一起去重 | 先用 `wide.py inspect A=原表.csv B=补表.json` 核对字段和空白，按[宽表指南](references/wide.md)建立本次计划。运行 `wide.py run plan.json 新目录 A=原表.csv B=补表.json`。用 `cells.jsonl` 交叉核对原格和去向，按 `columns.json` 复核分母 |
| 原始 JSON 同一个对象内字段重名 | 用 [jsonkeys.py](references/jsonkeys.md) 在原文件定位首次及重复出现的行列。默认隐藏路径，保留两处证据，先确认来源再修正。跨行测量判重另用观测主键 |
| JSON 文档中有明确的对象数组或表头加矩阵 | 先按[原文件路径取表](references/sourceview.md)逐行核对字段类型，保留数字原文。用 `sourceview.py run long case.json bindings.json rules.json 新目录` 一次运行取表、清洗和回读。已直接生成转录证据，宽表用 `wide`。另查未映射字段、缺项和代表记录的原路径 |
| 其他嵌套材料、复合格、表头多级、需裁定来源或自定义存储修复 | 在工作区保留本次可执行的读取、拆分和裁决脚本。按[映射与复核](references/mapping.md)给每个分量独立坐标，再使用兼容的步骤 |

先把一个正常值、一个缺失值和一个边界情形从原文追到最终交付字段，逐项核对字典和工单，材料中没有的情形如实注明。随后在全量上执行，勿把核查用的小样当成全量。证据能确定存储或编码错误时，按要求记录原始文本、修复依据、可逆操作和结果。不唯一时保留原文及未决原因。

## 按工单做决定

- 先建立每个指标的规则表，记录来源定位、别名、源单位到目标单位的公式、有效范围、缺失语义、质控动作、精度和冲突优先级。单位列、标题、脚注相互矛盾时按工单规定裁决。没有依据就标记待核，不能只因数量级异常就自动乘除 100 或 1000。
- 保留每格原文和原坐标。先按字典识别空白、哨兵值、未检出、低于检出限、未披露及真零，再解析数值。区间、负号、分隔符、科学计数法和脚注要分别处理。确有映射才修复乱码、日期和别名。保留原始精度、换算因子和修复前后值。
- 按规则指定的阶段做 QC。默认在统一单位后、显示舍入前比较上下限和重复值。明确排除、保留并告警、待核是三种不同判断。同键同值保留代表和全部出处。同键异值按明示权威级别处理，优先级相同且无法裁定则隔离冲突。不要用均值、最新行或近似拼写擅自解决。
- 对已发表的汇总表，不填补缺失或无效值，不推算个体数据、样本分布或总体统计量。限定在工单要求的现有数字、换算和质量计数。只有原文能直接证实且允许纠正时才修复数值，否则按约定留空并说明。清洗无法改变源研究本身的假设。

## 执行与核验

本地需要 Python 3.10+ 标准库。`S` 指向本 Skill 所在目录。以下只演示自造电网数据。

```sh
python3 -B "$S/scripts/demo.py"
python3 -B "$S/scripts/demo_wide.py"
python3 -B "$S/scripts/ledger.py" run "$S/assets/grid.csv" "$S/assets/grid.rules.json" audit-example
python3 -B "$S/scripts/ledger.py" check audit-example --table "$S/assets/grid.csv" --rules "$S/assets/grid.rules.json"
```

若一次转录修复会改变同一主键下的可用记录，必须从原表重做整组判断。只修改出错那行会漏掉其它表中本来有效、现在有冲突的值。先对照 `changes.json` 和 `impact.json`，再检查 `cells.json` 的 `prior`、`representative` 与实际交付。满足[映射要求](references/transcript.md)时，下面是仅按示例路径演示的入口。

```sh
python3 -B "$S/scripts/transcript.py" run long rules.json stage main=source.csv --repairs repairs.json
python3 -B "$S/scripts/transcript.py" check long rules.json stage main=source.csv --repairs repairs.json
# 按实际要求生成 result.json 并写明交付字段映射后运行
python3 -B "$S/scripts/delivery.py" stage/cells.json result.json delivery-map.json
```

处理真实任务时替换两个输入和新建的输出目录。按 [规则格式和字段说明](references/rules.md) 写本次配置，不沿用示例数值。工单与默认逻辑不同，优先按工单写适配代码，仍可用 `measure.parse_number`、`measure.render` 和 `contract.coverage`。不要为迁就脚本改动原要求。

1. 从原表和实际处置日志各自生成来源坐标列表，比较多重集合。随后独立回读清洗表和报告，逐项核对条数、问题分母、分层合计、重复组成员与代表、目标单位、边界和精度。一个观测只有一个最终去向，可以有多个问题。输出总数相同不足以证明没有漏行。
2. 对每种换算复核至少一个非零值和边界值，能逆算时用未舍入值逆算。检查仍有风险的冲突、全列缺失、非数值、越界、单位未知和 QC 命中，确认未混入可用集。审计重放能验证内部一致性，不能代替核对字典。
3. 提交可用表、质量报告、逐条原值与动作、排除及待核项、规则、版本和可执行重跑入口。每个关键判断要能回到文件、表、行列或 JSON 路径和具体条款。把适配、转换、输出步骤都包含进去。明确没做的部分、对下游统计/制图的限制及复查建议。

托管环境使用 `/app/work` 做中间处理，将实际文件放在 `/app/output`。`/app/output/result.json` 须含源 `case_id` 及工单的**全部原始输出字段**，按要求内嵌实值或提供真实可访问的相对路径。保留约定类型和层级，使用标准 JSON，禁止 NaN。最后读回并执行下列检查。

```sh
python3 -B "$S/scripts/contract.py" check /input/case.json /app/output/result.json
```

这个检查只核对顶层字段和标识。契约是自然语言时，用 `--fields` 后列出真实字段，另行检查嵌套结构、有效性及附件存在性。若有缺材料、不可判断或执行失败，分别报告原因与影响范围，保留能复核的结果。对照每条输出约定检查数值、单位、顺序、字段类型、文件引用及范围。未要求统计或制图时，也说明哪些键与分母可用，哪些缺测、冲突或精度限制会阻碍比较。空表、损坏文件、编码不明或写入权限不足时停止相应步骤，不能用空表代表成功。
