# 从原始表到最终契约

单层表头、一个测量格对应一个标量时，优先使用[可重放的多表入口](wide.md)。下文示范自定义适配时怎样核对坐标。

## 先定坐标，再展平

物理坐标回答“值从哪来”。业务键回答“描述的是哪一个量”。前者包括原材料路径、表或页、原始行号与列标识，后者使用字典明确的组别、时期、统计量、指标等维度。两个源位置可以指向同一个业务键。聚合表中常见的同一组、不同统计量必须分开。

工单规定的行列范围先形成坐标清单。展开时不要通过“值非空”筛选列，也不要把备注、页码或汇总标题当测量。一个位置被要求拆出多个分量时，将分量名加入坐标。原始列不存在属于缺材料，存在但数值为空属于缺测。不要用同一个空串代替这两件事。

以下是独立的自造宽表示例。字典把 `a` 和 `b` 分别定义为以 kW 和 MW 表示的同一季度平均功率。示例用已知表结构生成期望坐标，再从实际日志读取观测到的坐标。实际工作应让期望集来自原表的工作范围，绝不能直接复制结果清单当作期望集。

```python
# 从仓库根目录执行，可替换 S 和原表的读取方式
from pathlib import Path
import sys
S = Path("skills/measure-ledger")
sys.path.insert(0, str(S / "scripts"))
from measure import reconcile
from ledger import project, summarize
from contract import coverage

sheets = {
    "a": [{"site": "001", "avg": "10"}, {"site": "007", "avg": None}],
    "b": [{"site": "001", "avg": "0.010"}, {"site": "018", "avg": "0.012"}],
}
expected = [f"/{s}/{i}/avg" for s, data in sheets.items() for i in range(len(data))]
obs = []
for table, unit in [("a", "kW"), ("b", "MW")]:
    for i, src in enumerate(sheets[table]):
        obs.append(dict(ref=f"/{table}/{i}/avg", site=src["site"], metric="mean",
                        x=src["avg"], u=unit))
rules = {
    "keys": ["site"], "metric": "metric", "source": "ref", "unit": "u", "value": "x",
    "metrics": {"mean": {"target": "kW", "units": {"MW": "1000"},
                         "basis": "Demo table headers a and b, same quarter"}}
}
rows, groups = reconcile(obs, rules)
diff = coverage(expected, [r["source"] for r in rows])
if not diff["matches"]:
    raise ValueError(diff)
print(summarize(rows, groups)["actions"])
print([(r["key"]["site"], r["value"]) for r in project(rows)])
```

示例应有 2 条可用、1 条重复、1 条缺失。站点 001 为 10 kW，018 为 12 kW。007 没有可用读数。实际提交应将原表、展平代码和 `obs` 一并留存，使用 `ledger.py run` 写出完整的审计目录。若表头是动态字符串，构造 JSON Pointer 时对 `~` 和 `/` 分别编码为 `~0` 和 `~1`。

## 不适合直接套长表引擎的情况

- 工单指定小数位、有效数字或允许差值的判断阶段时，严格使用指定阶段。比较浮点相近读数要先说明容差和单位。近似相等不保证传递，不能用链式合并隐去首尾冲突。
- 确认量纲再换算。百分数和百分点、总量和率、计数和比例、标准差和标准误、样本内和跨样本汇总不可替代。均值、上下限和不确定度分别转换。温度差只乘因子，不叠加绝对温度的偏移。没有分母时不推回人数。
- 表注定义了同行字段的一致性关系时，单独验证，如下界 ≤ 点估计 ≤ 上界、单位与指标配对、有效分母。只在工单声明互斥且穷尽的分组上核对合计。保留舍入误差的出处，不强制调平。
- 候选为可纠正的存储错误时，记录原字节、编码、原值、规则依据、修复值和可逆性。修复有多解，或源字节已被替换时标待核。日期只按声明格式解析。缺少时区时不可猜测 UTC。
- 若工单要求同键冲突优先正式勘误版本，先检查每个版本的来源与 QC，再按工单裁决。若另有整组隔离要求，不能先删除不合格记录再令其它副本无条件通过。注明未选记录的去向和裁决依据。

## 最后一公里

1. 读回实际的表与日志。按每个源坐标检查原文、规范值、去向、对应输出键是否齐全。`contract.py coverage expected.json observed.json` 接收两个非空 JSON 数组，元素可为字符串、整数、非空组合坐标。顺序无关，重复次数有关。工单另有排序要求时单独验证。
2. 为每个原始契约字段列出内容、类型、来源及核查方式。契约若是说明文字或嵌套描述表，应人工读懂后写适配器，不能把说明文字本身照抄进结果。原 ID 逐字保留。分清用户要求返回完整结果、受影响子集还是文件路径。
3. 用实际产物重算报告。记录处置总数、按字段的缺失/异常次数与比例、单位变更次数、重复组和冲突组、受影响行、未覆盖数据、规则依据、可用范围与重跑命令。标记分母是原始行、长表观测、唯一键还是最终保留值。无统计需求时不要把质量计数变成总体推论。
4. 固化原始文件的字节摘要、适配代码、配置、软件版本、实际运行命令与反馈。核对引用文件存在且可打开。进入下游计算之前，对未决项、截断、精度限制和无法核实的证据明确标注。
