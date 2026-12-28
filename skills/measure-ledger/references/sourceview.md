# 从嵌套 JSON 追到原始测量

如果工单指定的原表在一个 JSON 对象里，先确认数组路径、表头、列的含义、主键、单位和缺测标记。用 `sourceview.py` 可以直接提交原文件和映射，让同一条命令完成定位、[按证据修复](transcript.md)、清洗和逐格回读。适用于有完整观测行的对象数组，以及同一文件内由独立表头数组和等宽行数组组成的表。

## 用自造的电力公告试跑

在本 Skill 目录执行。使用 Python 3.10 及以上的标准库，示例目录必须是新目录。示例只用本目录已有的合成公告、字典和修复记录。

```sh
python -B scripts/demo_sourceview.py --example sample
python -B scripts/sourceview.py inspect sample/publication.json /document/appendix/0/body
python -B scripts/sourceview.py check long sample/publication.json sample/bindings.json assets/notice.rules.json sample/view --repairs assets/notice.repairs.json
```

例中 12 条记录、96 个字段。有 4 条保留、1 条重复、2 条冲突、2 条待核、2 条缺测、1 条排除。第一行的 `0.50†` 有脚注依据，去掉标记后由 MW 换算成 500.0 kW。第二行也写 500 kW。同一观测只保留一次。在 `sample/view/observations.jsonl` 中，第二行的 `accountable_to` 指向第一行原字段 `/document/appendix/0/body/0/raw~1value`。例子逐项核对原 CSV 和嵌套版本的 11 个决定与来源字段。

## 为自己的材料写映射

先看任务正文和源材料，再用 `contract.py inspect` 确认外层结构。`sourceview.py inspect` 的最后一个参数是要看的数组路径。它扫描所有行，按类型统计字段和矩阵宽度，不打印测量值。空字符串路径表示文档自身。混合行类型请先解释来源，不要补齐成同一类型。

以下映射对应上面的合成例子。表名、列名、证据文字和路径均须换成当前材料的实际约定。

```json
{
  "main": {
    "basis": "例表附录 A，每一行对应一项已发表的汇总值",
    "rows": "/document/appendix/0/body",
    "fields": {
      "cell": "/id",
      "zone": "/panel/area",
      "quarter": "/panel/quarter",
      "indicator": "/metric",
      "reading": "/raw~1value",
      "uom": "/unit~0print",
      "flag": "/qc",
      "page": "/page"
    }
  }
}
```

- `rows` 是从文档根出发的 JSON Pointer。`fields` 左侧给出清洗规则使用的列名，右侧是相对每行的路径。数组下标从 0 开始。名称内的 `/` 写作 `~1`，`~` 写作 `~0`。示例的真实列名是 `raw/value` 和 `unit~print`。
- 矩阵另给 `"headers": "/table/column_names"`，字段右侧改用精确表头文字，例如 `{"reading":"发电量 (MW)"}`。表头顺序改变时按名称匹配。宽度不一致、表头重名和重复使用同一列都会停止。列标题和单元格各有原始路径。
- 默认要求每个字段在每行都存在。仅当字典明确允许某个叶字段省略并按空值处理时，在该表声明 `"absent_as_null": ["reading"]`，在 `basis` 说明依据。缺父对象、数组越界、列在整表都缺、缺表头时停止。缺字段保留 `kind=absent` 和预期路径，这个路径指向的字段并不存在。显式空值为 `null`，空字符串为文本。是否可用由工单及清洗规则决定。
- 长表只使用 `main`。一张或多张宽表用 [宽表计划](wide.md)中的各表 ID。宽表可分别来自矩阵和对象数组。这里中间表统一为 UTF-8 JSON，字典和计划里去掉仅适用于 CSV 的编码与分隔符选项。每张原表只投影一次。不要把额外的录入校正写入路径映射。

在新目录运行。没有明确修复证据时不要带 `--repairs`。需要修复时，运行和回读两步都传同一份独立的修复记录。宽表把两条命令中的 `long` 改为 `wide`，规则文件换为实际宽表计划。

```sh
python -B scripts/sourceview.py run long case.json bindings.json rules.json audit-dir
python -B scripts/sourceview.py check long case.json bindings.json rules.json audit-dir
```

## 核对后再交付

1. 读取 `sources.json` 检查原件摘要、各表行数、字段类型、未映射顶层列及测量数。未映射清单只覆盖每行顶层，多层对象的其他兄弟字段仍须直接核对。核实原始值、单位、质控和完整身份字段均有去向。数组宽度和路径一致无法证明字段语义正确。
2. `fields.jsonl` 用 `cell` 连接投影后的原格与源文件的 `pointer`。数字保留原始 JSON 数字词形，文本保留 JSON 解码后的字符串。原件的空格、字符串转义和外围元数据不写入投影。独立保管原件，回放时提供原件和外置规则。没有原件不得宣称已核对原路径。
3. `observations.jsonl` 每个测量一行，列出原位置、修复涉及的字段路径、原始值、最终处置、单位和保留项位置。核查一个正常值、一个缺测和一个冲突。对照 `cells.json` 的原因与修复前后状态、`audit/clean.json` 的保留项和 `audit/report.json` 的分母。最后用 `delivery.py` 检查写进实际交付文件的字段。
4. `check` 使用独立输入重建全套证据。即使只更改未映射的元数据，原文件的摘要也会不同。若有差异，先核对版本、路径和字典，另建目录重跑。勿运行待核交付包中的脚本。

受限于内存，工具会读取整个 JSON。它不解析 PDF、多层合并表头、字符串内嵌表格、跨文件数组或透视拆分。遇到这类材料，另写并保留本次可复跑的适配步骤。无法确定表格位置、来源优先级或修复方向时，保留证据并报告限制。
