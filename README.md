# Measure Ledger

**先换算，再判重，最后舍入。** 一个给 AI 助手用的科研表格清洗 Skill，附带可以单独运行的离线 Python 工具。拿到汇总表、数据字典和质控规则后，它把每项结果连接到原始单元格，让你能从清洗表往回检查。

[清洗汇总表](skills/measure-ledger/SKILL.md) · [核对多表](skills/join-audit/SKILL.md) · [核对文献](skills/excerpt-check/SKILL.md) · [独立单位与统计](skills/unit-of-analysis/SKILL.md) · [自造数据](skills/measure-ledger/assets/grid.csv) · [字段规则](skills/measure-ledger/references/rules.md) · [跨表示例](skills/measure-ledger/references/mapping.md) · [English](README.en.md)

| 原表中的两条记录 | 规范化后 | 程序怎么决定 |
| --- | --- | --- |
| `０．５０ MW` 和 `5e2 kW` | 同为 500 kW | 同一业务键，保留一条并记录副本去向 |
| `620 kW` 带警告，`0.62 MW` 通过质控 | 同为 620 kW | 按示例规则保留无警告的记录，保留两处原文 |
| `40.041 kW` 和 `40.042 kW` | 显示时都为 40.0 kW | 原数不同，标记冲突并等待复核 |

## 读取时，两个不同的数字会合成一个吗

在 JSON 里，`100.0000000000000000001` 和 `100.0000000000000000002` 可能在进入清洗前就被浮点读取器压成同一个数。[按文件路径取表](skills/measure-ledger/references/sourceview.md)保留数字的原始写法，把每条决定连回原件。试跑后，在 `sample/view/observations.jsonl` 里对照第二条的原位置和被保留记录的位置。

```sh
python -B skills/measure-ledger/scripts/demo_sourceview.py --example sample
python -B tests/scale_sourceview.py
```

合成压力测试故意构造了 300 对这种冲突和 300 个贴近阈值的越界值。逐项核对 3,600 条观测，检查值、状态、原路径和保留依据。请用新的示例目录。

如果一个对象里的同一字段出现两次，先运行 `python -B skills/measure-ledger/scripts/jsonkeys.py case.json`。[原件定位](skills/measure-ledger/references/jsonkeys.md)会列出两处键的行、列和字节下标。默认隐藏字段名和值。支持按行检查 JSONL，遇到重复时退出码为 1，原件保持不变。

## 两份缺测记录能拼出完美数据吗

两版简报分别写着 `4 [3, NA]` 和 `NA [3, 5]`。逐列取首个非空值，会拼出从未报告过的 `4 [3, 5]`。用[同格核对](skills/measure-ledger/references/bundles.md)从结果追到每个分量所在的原文位置，找出这种误拼。演示也会检查计数相同但分母不同的百分比，以及需分别换算的温度和温差。

```sh
python -B skills/measure-ledger/scripts/demo_bundles.py
python -B tests/scale_bundles.py
```

## 为什么修复一格要重查另一张表

原公告写着 12 kW，副本写着 `13*`。去掉已证实的脚注后，两份数据发生冲突。原来可以使用的 12 kW 也应退出结果表。用[转录与交付检查](skills/measure-ledger/references/transcript.md)重跑下列自造例子，可以看到 6 处直接修复如何改变另外 2 条记录的去向，以及常见导出错误能否被逐项查出。

```sh
python -B skills/measure-ledger/scripts/demo_transcript.py
python -B tests/scale_transcript.py
```

## 一分钟复现

Python 3.10+ 即可，零第三方依赖。下载仓库后，在根目录运行。示例只在临时目录操作，不调用任何在线模型。

```sh
python -B skills/measure-ledger/scripts/demo.py
```

输出中 `equal_groups_rounded` 是按显示值判等的 3 组，`equal_groups_exact` 是真正等值的 2 组。程序还会故意改动临时副本中的一个读数，让你看到为什么只核对总行数会漏错。

## 两个零值也会被放错位置

一张自造公告的均值和峰值都为零。交换两个统计量标签后，原值、行数、来源坐标全部能对上。按[列映射](skills/measure-ledger/assets/wide.plan.json)回读时，可以查出均值被写成峰值。运行下面的对照，查看同一份日志上三种检查各能发现哪些错误。

```sh
python -B skills/measure-ledger/scripts/demo_wide.py
```

[多表指南](skills/measure-ledger/references/wide.md)演示如何展开 9 行里的 27 个测量格，再从结果找回原表。全空的列、不同单位的副本、被舍入掩盖的冲突都有单独记录。

## 在自己的表上运行

把 [measure-ledger 目录](skills/measure-ledger)交给支持 Skill 的助手，或直接运行脚本。先用示例生成可逐条查看的证据目录。

```sh
python -B skills/measure-ledger/scripts/ledger.py run skills/measure-ledger/assets/grid.csv skills/measure-ledger/assets/grid.rules.json audit-example
python -B skills/measure-ledger/scripts/ledger.py check audit-example --table skills/measure-ledger/assets/grid.csv --rules skills/measure-ledger/assets/grid.rules.json
```

打开 `audit-example/clean.json` 看 6 条可用结果。`ledger.jsonl` 中有全部 18 条的原文和去向。`groups.json` 标记同键副本和冲突。`report.json` 按字段、问题类型和指标汇总，并列出需人工复核的记录。再次运行请使用新目录。

处理自己的数据时替换表格和 [JSON 配置](skills/measure-ledger/assets/grid.rules.json)，在动手前核对键、单位、缺失定义和质控口径。支持 CSV、TSV 和 JSON 的长表与单值宽表。复杂日期、复合区间及特殊来源优先级按数据工单写适配器。无证据的数字不会被自动补齐。软件只能检查你提供的规则和材料，无法证明原研究结论正确。

**隐私**　离线脚本不联网。证据目录含原始记录的副本，分享前请脱敏。使用外部助手时，数据的处理取决于该助手的配置。

## 合并后，哪一组均值更高？

[Join Audit](skills/join-audit/SKILL.md) 把清洗后的测量表和另一张标签表接起来。样例的 6 次有效测量中，一台设备有 3 次巡检。直接按设备号合并，试验组均值是 **15 Wh**，高于对照组的 **14 Wh**。每次测量计一次，试验组只有 **13 Wh**。两种算法使用完全相同的 6 次测量。

![同一批次按测量记录计权和按巡检记录计权，结论相反。](docs/join-audit.svg)

```sh
python -B skills/join-audit/scripts/study.py demo join-example
python -B skills/join-audit/scripts/study.py verify join-example --original skills/join-audit/assets/plan.json
```

本地打开 `join-example/report.html`，展开分组下的说明，便能追到第 2 条测量和巡检表第 2、3、4 条。工具支持 CSV、TSV 和离线 SQLite，也能用 [claims.py](skills/join-audit/scripts/claims.py) 复核助手最后抄入 JSON 的数字。若每条巡检才是研究对象，请使用符合问题的计数单位。

[规则](skills/join-audit/references/plan.md) · [合成数据](skills/join-audit/assets/runs.csv) · [方法及对照](skills/join-audit/SUBMISSION.md)

### 两份导出表各有 11 行，为什么均值变了？

在[风洞样例](skills/join-audit/assets/contrast.json)中，修改版的平均载荷增加 **1.292 N**。比较能逐条对应的 7 对记录，实际平均改变量只有 **0.144 N**。前者用两边各自有效的记录，后者固定观察对象。重复编号、缺测和单侧新增的记录会改变这两种算法的差距。

```sh
python -B skills/join-audit/scripts/study.py reconcile-demo wind-tunnel
python -B skills/join-audit/scripts/study.py verify wind-tunnel --original skills/join-audit/assets/contrast.json
```

打开 `wind-tunnel/report.html` 看四个均值与样本量。按组号从 `locators.jsonl` 回到原始行核实。没有稳定编号时可以[按记录和出现次数核对](skills/join-audit/references/reconcile.md)，无法据此判断某个个体改了多少。

## 摘录时，负号去哪了？

[Excerpt Check](skills/excerpt-check/SKILL.md) 让助手从同一实验的两份摘录回到[原句](skills/excerpt-check/assets/page4.txt#L7)。在虚构的第 4 页，C 板背阴处温度为 **−4 °C**。

| 摘录 | 换算为摄氏度 | 核对结果 |
| --- | ---: | --- |
| E06 · 4.0 °C | 4.0 | 待核。与原句相差一个负号 |
| E19 · 269.15 K | −4.0 | 和同一位置的原文一致，保留 |

```sh
python -B skills/excerpt-check/scripts/excerpts.py demo excerpt-example
python -B skills/excerpt-check/scripts/excerpts.py verify skills/excerpt-check/assets/plan.json excerpt-example
python -B tests/compare_excerpts.py
```

打开 `excerpt-example/report.html`，展开 E06 看原始字段，点 R00019 对照另一份摘录。19 条自造记录中保留 8 条、3 条为副本、8 条待核。保留项有 6 条能对应原句，2 条只有文献定位。上限、区间、误差与点值分列，方便复核及统计。

[字段与换算表](skills/excerpt-check/assets/plan.json) · [原文定位与交付检查](skills/excerpt-check/references/evidence.md) · [三组方法对照](skills/excerpt-check/SUBMISSION.md)

### 两个 460.0，哪一个来自原表？

[虚构的涂层表](skills/excerpt-check/assets/coating-source.csv)把单位放在表头。A1 第一次重复的热通量为 46,0041 mW/cm²，第二次为 46,0042 mW/cm²。换算成 W/m² 后显示都是 460.0。若只按显示值核对，把两行对调也看不出来。

```sh
python -B skills/excerpt-check/scripts/excerpts.py run skills/excerpt-check/assets/table-plan.json coating-example
python -B skills/excerpt-check/scripts/excerpts.py verify skills/excerpt-check/assets/table-plan.json coating-example
python -B tests/compare_excerpt_tables.py
```

打开 `coating-example/report.html` 搜 C04，核对表头、行号、重复号和两个有理数。[原表索引](skills/excerpt-check/assets/table-index.json)没有填写任何待查数值。29 条自造摘录中，6 条本应待核的记录在只按位置和单位清洗时进了统计表。独立读取原表后，6 条都被隔离。[交付映射](skills/excerpt-check/references/evidence.md#交付表)还能按现有字段名准备和复核结果行。

### 两个查询都返回 6 行，为什么还要查？

[测点示例](skills/excerpt-check/references/scope.md)只改了 P2 的别名，6 条保留、2 条副本和 3 条待核都没变。A03 仍是副本，却从 A01 指向了 A02。B01 进入保留表，C02 离开。下面的导出故意用重复的 C01 顶掉 B01，预期退出码为 3。打开 `delta.html` 查看。只需 Python 3.10 以上版本。

```sh
python -B skills/excerpt-check/scripts/scope_check.py skills/excerpt-check/assets/ports-draft.json skills/excerpt-check/assets/ports-current.json delta.json --preview delta.html --export skills/excerpt-check/assets/ports-query.csv
python -B tests/scale_excerpt_scope.py
```

## 128 条读数，究竟有多少个独立样本？

同一台设备的 8 条技术读数共用一套硬件。把它们当成 8 台设备会让均值差看起来比实际更精确。[Unit of Analysis](skills/unit-of-analysis/SKILL.md) 把读数、设备和比较逐级对齐。这个自造例子里两种算法使用相同的 128 条有效读数。

| 分析口径 | 每组 n | 修订组减参照组 | 95% 区间 |
| --- | ---: | ---: | ---: |
| 每条读数独立，错误示范 | 64 | 0.60 mV | [0.305, 0.895] mV |
| 每台设备独立 | 8 | 0.60 mV | [−0.359, 1.559] mV |

设备层面的区间包含零。把技术读数增加一倍，设备数不变，区间仍然相同。这个扩展需单独准备 [NumPy 和 SciPy](skills/unit-of-analysis/references/input.md)，XLSX 另需 openpyxl。其他三个工具仍可仅用标准库运行。

```sh
python -B skills/unit-of-analysis/scripts/units.py demo unit-example
python -B skills/unit-of-analysis/scripts/units.py verify skills/unit-of-analysis/assets/calibration.json unit-example
python -B skills/unit-of-analysis/scripts/compare_example.py
```

打开 `unit-example/report.html`。悬停查看每台设备的数值，按 `units.csv` 的原始记录号在 `decisions.csv` 核对换算与去向。参见[分析计划](skills/unit-of-analysis/assets/calibration.json)、[统计方法](skills/unit-of-analysis/references/methods.md)和[示例对照](skills/unit-of-analysis/SUBMISSION.md)。

## 复核与贡献

```sh
python -B -m unittest discover -s tests -v
```

欢迎提交合成输入、预期处置与差异说明。不要在 issue 上传私人数据或原始会话。本项目使用 AI 辅助开发，采用 [MIT 许可](LICENSE)。[玻尔参赛说明与对照](skills/measure-ledger/SUBMISSION.md)区分了本地示例与官方实测。
