# Excerpt Check · 文献数据清洗与标准化

[作品和示例](https://github.com/Ynotfound/measure-ledger/tree/main/skills/excerpt-check) · [对照实验](https://github.com/Ynotfound/measure-ledger/blob/main/tests/compare_excerpts.py) · [回归测试](https://github.com/Ynotfound/measure-ledger/blob/main/tests/test_excerpt_check.py)

## 好任务

两次摘录指向同一格，分别写着 4 °C 和 269.15 K。统一单位后得到 4 °C 和 −4 °C。仅靠换算无法裁决哪次漏了符号。回看原句，才能知道应该采用哪条。另一种错误更隐蔽，抽取程序把检测上限 `< 5` 抄成数值 `5`。一旦混进均值列，后面很难察觉。

这个 Skill 针对论文测量记录的二次核对。输入包括有来源定位的长表、领域规则与可选的独立原文文本。输出中保留出处、实验上下文、问题清单、换算公式、逐条变化和副本指向。即使只拿到出处，也能清洗数据并标注证据缺口。

## 好作品

在本目录使用 Python 3.10 及以上版本。无需安装第三方库，脚本离线运行。首次演示选择一个不存在的输出目录。

```sh
python -B scripts/excerpts.py demo sample-check
python -B scripts/excerpts.py verify assets/plan.json sample-check
```

打开 `sample-check/report.html`，展开 E06 的字段，核对第 7 行高亮的负号，再点同一观测的 R00019。查看 E04 和 E17 的不等号差异。用 `measurements.json` 读取精确量，用 `measurements.csv` 导入分析环境。`ledger.jsonl` 按输入原序保留所有摘录。每条冲突均可按 `ref` 找回。

**换材料时**　复制 [计划](assets/plan.json)，按[规则表](references/rules.md)重填来源、列名映射、实验键、允许的单位与数字格式。按[证据说明](references/evidence.md)准备原文位置。`run` 生成中间材料，`verify` 从头计算核对全部产物。`handoff.py` 可按原交付格式核查输出表中的漏行、重复 ID、单位、类型和数值。按 [SKILL.md](SKILL.md) 把有据可查的结果放回本次规定的结构。

**区别摘录和实验**　先用论文、位置和实验条件限定候选。同一张表、同样的读数，若来自不同重复号，仍是两次观测。原文核对通过独立的行号与两侧文字回读，不搜索抽取程序给出的数字。若把比较符切到引文外、同一段文字被重复用作不同观测依据，或两次摘录显示相等但精确值不同，工具会提示复核。

## 好效果

随附 19 条虚构记录，包括两种抽取格式、七处可核对的文本、温差与绝对温度、区间、上限、不同重复号、错误符号、漏抄条件、未知单位和缺失。判据是每个抽取 ID 的处置是否与逐条列出的样例标注一致。三组使用相同的输入、单位表、上下文键、范围和出错标记。先改变判重精度，再接入已有原句。

| 核查方法 | 符合标注 | 与标注不一致的 ID |
| --- | ---: | --- |
| 舍入后比较，只有定位 | 14 / 19 | E04、E07、E08、E09、E19 |
| 精确比较，只有定位 | 16 / 19 | E04、E07、E19 |
| 精确比较，有原句时回读 | 19 / 19 | 无 |

E08、E09 分别为 460.041 和 460.042 W/m²，显示均为 460.0 W/m²。两个原数并不相同，缺少原文时均待核。E07 的读数正确，条件却与给定定位不符。E04 与 E19 各有一条错误的同组摘录，依原文得以保留。

最终示例保留 8 条，其中 6 条与原文片段一致，2 条仅有来源定位。另有 3 条副本、8 条待核。完整仓库中运行 `python -B tests/compare_excerpts.py` 可复算三组差异。

### 原表复核

表格里的单位常在表头。为每格手写一份数值和单位，既费时又容易把待核摘录抄回证据。[涂层研究示例](assets/coating-source.csv)用一张含小数逗号、复合单位、独立重复和未决脚注的虚构原表，配一张含 29 条记录的[摘录表](assets/coating-extract.csv)。[索引](assets/table-index.json)只填写哪些列代表行标、条件和指标。程序独立读取 6 行、3 个指标，共 18 格。温度和热通量从表头读单位，发射率从同一行的 Scale 列读单位。

```sh
python -B scripts/excerpts.py run assets/table-plan.json coating
python -B scripts/excerpts.py verify assets/table-plan.json coating
python -B scripts/handoff.py assets/table-plan.json rows.json assets/table-handoff.json --export-rows
```

在 `coating/report.html` 查看 C04 与 C05。两条都指向 p6/T2/A1 的第 1 次重复。原格写 46,0041 mW/cm²。乘 10 得 460.041 W/m²，与 C05 的 0.460041 kW/m² 相同。C04 的 460.042 W/m² 恰好属于第 2 次重复，按一位小数显示却看不出差别。两次实验分别保留。对 C21，原格有未解析的脚注星号，不能直接当作 94 W/m² 使用。`rows.json` 是按字段映射准备的草稿数组，仅对保留项填写统计值。合成实际答案后，用同一映射复核交付结果。

[新对照](https://github.com/Ynotfound/measure-ledger/blob/main/tests/compare_excerpt_tables.py)在第一次运行前固定每条 ID 的处置和代表 ID，两个条件保留相同摘录、单位、上下文与分组规则，只切换是否核对原表。

| 方法 | 处置与代表 ID 都相符 | 本应待核却进入统计表 | 保留 / 副本 / 待核 |
| --- | ---: | ---: | ---: |
| 精确换算和定位分组 | 17 / 29 | 6 | 14 / 2 / 13 |
| 再核对独立原表 | 29 / 29 | 0 | 13 / 3 / 13 |

两组的待核数量相同，但具体条目不同。前者误收 C09、C19、C21、C23、C24、C25，也把有原文支持的 C02 等条目留在待核区。后者保留的 13 条均能定位到原格，另有 4 处原格读数无法确认、1 处原格没有对应摘录。请对照本次任务决定后者是否漏抽。

在仓库根目录运行 `python -B tests/compare_excerpt_tables.py` 复算上表，运行 `python -B tests/scale_excerpt_tables.py` 生成另一组数据。后者对 2,000 次合成测量各生成一条正确摘录、一条误差被舍入掩盖的摘录和一条等价副本。按整数构造的独立参考逐行检查，6,000 条中三类各 2,000 条，CSV 与 JSON 统计表都只含有效读数。

前两版的 111 项文献测试包括 [35 项新增验证](https://github.com/Ynotfound/measure-ledger/blob/main/tests/test_excerpt_tables.py) 与 76 项既有回归测试。检查涵盖 256 组有理数换算、240 段随机温度与原句位置、原表行列置换、列标改变、双重单位冲突、文件边界、回填错误与证据定位。相同输入在 Windows 和 Linux 生成的两套十文件报告与 29 行映射数组分别逐字节一致。原有 19 行示例的十个产物与本次修订前相同。

### 同样的总数，换了哪些实验？

重复抽取往往进入 SQL 查询或人工筛选。遇到同名测点和独立重复，先在保留行上逐项省略实验条件，找出会撞在一起的观测。再对固定材料重算两版规则，按文件和记录号对齐。最后用实际查询核实每个位置都恰好出现一次。见[复现步骤、算法与边界](references/scope.md)。

```sh
python -B scripts/scope_check.py assets/table-plan.json assets/table-plan.json key.json --preview key.html
python -B scripts/scope_check.py assets/ports-draft.json assets/ports-current.json delta.json --preview delta.html --export assets/ports-query.csv
```

第一条返回 0。涂层原表中，省略重复号将使 3 对保留记录取到相同的键。C02 与 C07 数值相同，C05 与 C08 的差别被显示精度掩盖。读数都相同也不能直接认作同一次实验。

第二条特意提供错误的查询，返回 3。虚构的 11 行热通量摘录只改了 P2 的别名。两版都有 6 条保留、2 条副本、3 条待核。9 条记录的同组关系改变。A03 仍是副本，代表却从 A01 变成 A02。B01 和 C02 都没有修改本行解读，前者加入保留表，后者退出。查询又把 C01 重复了一次，漏掉 B01。未提供独立原文，别名是否正确需要另行核查。

[扩大复核](https://github.com/Ynotfound/measure-ledger/blob/main/tests/scale_excerpt_scope.py)先独立构造 3,072 条合成摘录及两版预期处置，再核对 6,144 个结果。随后分别检查三个均有 1,536 行的导出。

| 查询 | 仅看行数发现异常 | 核对位置、编号及重数 |
| --- | --- | --- |
| 逆序的正确结果 | 否 | 全部匹配 |
| 仍使用旧规则 | 否 | 混入 512 行，遗漏 512 行 |
| 模拟联表重复 | 否 | 重复 512 行，遗漏 512 行 |

在完整仓库运行 `python -B tests/scale_excerpt_scope.py` 即可复算。[本轮新增测试](https://github.com/Ynotfound/measure-ledger/blob/main/tests/test_excerpt_scope.py)用逐对枚举核对交叉计数，还覆盖 50,000 条的大组、重复编号、同键不同来源、查询错配、报告节选与复核。

上述结果只反映自造材料。没有使用官方固定案例或预写正式答案，没有据此推断相对平台基础 Agent 的收益。原文的真实性、OCR、校准、实验等价性及论文之间的科学冲突仍要由材料和领域判断决定。

本次扩展的方案设计、代码、合成样例、测试与文字由 OpenAI Codex 完成，按 MIT 许可公开。制作记录限于本题公开说明、独立项目工作台中的实际操作和结果，含这次修订时读取的既有公开版本，工作路径使用占位符。不含私人会话或真实论文数据。如需反馈，请在仓库提交最小合成示例、预期处置与复现命令。
