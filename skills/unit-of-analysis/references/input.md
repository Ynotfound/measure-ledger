# 输入、执行与复核

## 依赖

Python 3.10 及以上，NumPy 1.23.5 及以上、SciPy 1.10 及以上。XLSX 另需 openpyxl 3.1 及以上。范围见 [requirements.txt](../requirements.txt)，各库源自官方 PyPI 发行版。Windows 用 Python 3.11.1，Linux 用 3.12.3，本次验证均用 NumPy 2.4.6、SciPy 1.17.1、openpyxl 3.1.5。核心脚本无网络、模型或浏览器依赖。图表由代码绘制。环境准备好后可离线运行。若允许安装，可在自己的虚拟环境内运行 `python -m pip install -r requirements.txt`。封闭环境应先核查现有版本，不要联网补包。无 SciPy 时仍可用 inspect 核对普通表格，推断步骤须报告依赖缺口。

下列命令从本 Skill 目录运行，输出目录名可自选。原始文件只读。展示用输入是作者构造的装置标定数据。

```sh
python -B scripts/units.py inspect assets/readings.csv
python -B scripts/units.py run assets/calibration.json run-01
python -B scripts/units.py verify assets/calibration.json run-01
python -B scripts/compare_example.py
```

## 先选定来源

| 文件 | 怎么读 | 原始位置 |
| --- | --- | --- |
| CSV、TSV | UTF-8，可有 BOM，首行字段，列数须相同，按扩展名选分隔符 | 包含表头的逻辑记录号，引用字段内换行不另计行 |
| JSON | 对象数组，同字段，值为标量或 null，不允许重名键 | 从 0 开始的 JSON 指针 |
| XLSX | `inspect data.xlsx` 后加 `--sheet 名称`，拒绝公式和错误格 | 工作表和行号，日期转 ISO 格式 |
| SQLite | .db、.sqlite、.sqlite3。先 `inspect study.db`，后加 `--table measurements` | 以主键元组或未遮蔽的 rowid 排序并定位 |

使用已获许可、静态、一致的源文件。遇到数据库活动日志，向提供方要一致快照，不要移走日志。只读访问给定表，拒绝视图和虚拟表。原表查询用带引号的字段名并记录在 query.sql。字段声明是数据库类型，不能推出计量单位。另核实实际存储类型、连接键和编码。源是多表或需要连接时，先显式用只读 SQL 生成有稳定行标识的平表。将 SQL 和绑定值、源表行数、孤立键、连接前后行数、重复主键及汇总交叉核对留在证据目录。工具本身不自动连接。来自同一数据的多个文件可按键核对，不能互相当独立验证集。

## 示例的字典与依据

[输入表](../assets/readings.csv) 和 [完整计划](../assets/calibration.json) 描述两种设置下各 8 台分别装配的设备。设备之间按独立处理，每台 8 条有效技术读数，设备均值等权。示例没有随机分派信息，不能断言设置导致变化。

| 字段 | 含义与规则 |
| --- | --- |
| device | 独立装置编号，跨设置唯一 |
| setting | reference 参照，revised 修订，比较方向为后者减前者 |
| reading | 设备内读数编号，与 device 构成记录键 |
| voltage | 电压。空串、NA、-999 是缺失。转换后允许 0 至 200 mV，含端点 |
| scale | V 乘 1000，mV 不变。其余值须核实 |

最后三行依次是哪些问题，可直接看 decisions.csv 的 reason 与 copy_of。示例总计 131 行，128 条读数进入汇总，包含 16 台设备。演示性的实际意义界值 0.5 mV 和 20% 损失上限由这个模拟场景设定，在研究中要独立给出依据。

## 编写新计划

一个 SQLite 配对分析示例，表名和字段均需换成实际值。这里每个受试者每阶段只测一次。

```json
{
  "case_id": "paired-demo",
  "source": {"path": "study.sqlite", "table": "measurements"},
  "basis": "subject 指独立受试者，visit 列给出同一人的两个阶段，记录键为表内主键。",
  "design": "paired",
  "unit_key": ["subject"],
  "record_key": ["reading_id"],
  "duplicates": "keep",
  "replicates": "stop",
  "group": "visit",
  "groups": ["before", "after"],
  "outcomes": [{"field":"duration","unit":"ms","method":"mean","bounds":[0,null]}],
  "missing": ["","NA"],
  "max_loss": 0.15,
  "confidence": 0.95,
  "seed": 12345
}
```

| 参数 | 规则 |
| --- | --- |
| case_id、source、basis | 标识、路径及选表、单位判据必填。source 可加 table 或 sheet、expected_rows、sha256。行数指筛选前的记录数 |
| design、unit_key | independent 或 paired。键是字段名数组，配对时两组共用同一个键。只有每行独立且有证据时才用字符串 `"row"`。组列不能拼进单位键掩盖跨组重复 |
| group、groups | 一并给出列名和有序标签数组。无组时一并省略，得到总体描述。数字分组按读取后的字符串给出，如 `["1","2"]` |
| filters | 可选，如 `{"phase":["final"],"site":["X","Y"]}`。字段间取交集，同字段标签取并集。筛选外记录不计损失 |
| record_key、duplicates | 可选记录键数组。默认 keep 保留重复键的原始证据并暂停推断。collapse_exact 仅在非缺失键相同且整条测量内容相同时合并（默认比对每一列），保留首条，记录其余去向。冲突全部隔离。无键时不凭数值删除 |
| export_locator | 可选，如 `{"field":"line_id","basis":"字典第 3 行，导出后生成的行号"}`。仅可搭配 collapse_exact。该列在全表必须非空、唯一且不参与键、筛选、组别、结局或计量单位。只在判重时略过这一个字段，原值和位置保留在 raw.json。严禁把时间、来源、批次等实质差异当作导出行号 |
| replicates | 默认 stop，同一独立对象同组多个有效读数须说明。mean 或 median 只适合同一目标的技术重复，不能任意汇总多个时间点。无单次读数编号时核验身份 |
| outcomes | 1 至 40 个对象。field、unit、method 必填。label 为显示名。method 取 mean、rank 或 describe。可选 bounds 为统一单位下界与上界，null 表示无限制。unit_field 指原单位列，convert 将明示的原单位乘正因子换到 unit。无单位列时必须已核实全列同单位。无量纲量标 `1` 并说明。important 只适用于均值差 |
| correlations | 预设列表，如 `[{"x":"length","y":"width","method":"spearman","group":"A"}]`。两字段必须同时列入 outcomes。仅限 pearson 或 spearman。有分组时每次限定一组，无组时省略 group |
| missing | 去掉边缘空白后的精确字符串匹配，空白和 null 始终缺失。跨字段标记不同或数值型哨兵存在多种写法时先核对并在有记录的预处理里显式转换。拒绝自动抽取混合文本中的数字 |
| max_loss、confidence、seed | 默认 0.2、0.95、2601。分别表示可容忍的损失上限、置信水平、随机种子。阈值为质控选项，无通用统计意义 |

同一计划共享单位、分组和筛选。不同研究设计分别建计划，跨计划推断若同属一族须合并校正。建议先做满足问题的最小分析。高维探索先缩小到预先约定的比较，避免大量重抽造成超时。

## 输出与故障定位

- raw.json 为含原始字段和值的逻辑快照，另需保留获准的源文件。plan.json 为执行过的计划。analysis.json 包含分母、各组统计、诊断、估计、去向、检验族和异常。report.html 可断网单独打开，各变量另存为 figure-NN.svg。
- decisions.csv 每行对应一个原始记录与一个结局。units.csv 含汇总值和原记录列表，未匹配对标为 included=0。clean.csv 是实际纳入的长表。data_checks_passed=0 表示数据还需处理，数值仅供定位。缺失按变量处理。CSV 中以公式符号开头的文本前置单引号，复算取 JSON 原值。
- manifest.json 列出脚本、环境、文件摘要、处理步骤、警告和阻断项。code/ 存放用到的脚本。复核需相同源、计划、代码、库版本与平台。目标目录内不要另放说明。跨系统仅比较数值和语义，不能要求文件摘要相同。
- verify 从原始表重新计算并逐文件比较。复核成功只代表可重现。部分结果的复核仍返回 3，并显示 replay_verified=true。出现异常先保留报错，核对列名、来源、版本、缺失和设计，未写完的目录不得交付。分析前后不要改原文件。敏感数据需控制本地输出目录的访问权限。
