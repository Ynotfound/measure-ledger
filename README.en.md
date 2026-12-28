# Measure Ledger

[Clean tables](skills/measure-ledger/SKILL.md) · [Audit joins](skills/join-audit/SKILL.md) · [Check paper excerpts](skills/excerpt-check/SKILL.md) · [Audit independent units](skills/unit-of-analysis/SKILL.md)

Which of these two readings can you safely collapse into one?

| Observations from the same group | Decision in the example |
| --- | --- |
| `0.62 MW` and `620 kW` | The same quantity. Keep the copy that passed QC and link the other one to it. |
| `40.041 kW` and `40.042 kW` | They both display as 40.0 kW. Their exact values disagree, so keep both in the conflict log. |

Measure Ledger is an offline Python library and a [skill for AI assistants](skills/measure-ledger/SKILL.md). It helps reconcile numerical tables from published reports with their codebooks. It keeps zeros, missing values, censored readings, unit errors and disputed copies distinct. The included instructions for agents are in Chinese.

## Can two distinct readings become one during import?

The JSON numbers `100.0000000000000000001` and `100.0000000000000000002` both round to 100.0 in binary64. [Source view](skills/measure-ledger/references/sourceview.md) keeps the original number tokens and traces each result back to its JSON Pointer. It accepts named records and matrices with a separate header array. Supply an explicit field map and a fresh output directory.

```sh
python -B skills/measure-ledger/scripts/demo_sourceview.py --example sample
python -B tests/scale_sourceview.py
```

Open `sample/view/observations.jsonl` to follow a duplicate back to the retained source. The stress test deliberately includes 300 pairs that collapse under float parsing and 300 values just above a limit. The expected decisions come from how the 3,600 synthetic records were constructed.

Repeated member names can silently replace an earlier reading. Run `python -B skills/measure-ledger/scripts/jsonkeys.py case.json` on the original file. [The locator](skills/measure-ledger/references/jsonkeys.md) gives both opening quotes by line, column and byte offset. Names and values stay hidden by default. Use `--jsonl` for one record per line or `--show-paths` to include member names. Exit codes are 0 for no repeats, 1 for repeats and 2 for invalid or unreadable input.

## Would you publish a value that appears in neither source?

Two copies of a station report give `4 [3, NA]` and `NA [3, 5]`. Taking the first available value in each column would create `4 [3, 5]`. The [compound cell audit](skills/measure-ledger/references/bundles.md) keeps the source version, column and character range for each component. It checks interval order, scales differences separately from temperatures and uses the original denominator when checking rounded percentages.

```sh
python -B skills/measure-ledger/scripts/demo_bundles.py
python -B tests/scale_bundles.py
```

The first command edits an endpoint in a temporary copy to test whether replay catches it. The second checks 5,120 synthetic records against independently generated decisions and exact values.

## Run the experiment

From the repository root with Python 3.10 or later, run this command. No packages, accounts or model calls are needed.

```sh
python -B skills/measure-ledger/scripts/demo.py
```

The two-quarter grid bulletin is entirely synthetic. One check replaces a source coordinate with a repeated one, leaving the total unchanged. Another edits a saved measurement. Both checks should detect the changes.

## Can two identical zeros be in the wrong places?

One row reports both mean and peak power as zero. Swap the statistic labels and every source coordinate, value and count still matches. The [wide-table adapter](skills/measure-ledger/scripts/wide.py) checks the declared field bindings too. Try three independent edits and an unchanged control.

```sh
python -B skills/measure-ledger/scripts/demo_wide.py
```

To keep the files, run these commands from the repository root with a fresh destination. The two tables and the [mapping plan](skills/measure-ledger/assets/wide.plan.json) are fictional.

```sh
S=skills/measure-ledger
A="$S/assets"
python -B "$S/scripts/wide.py" run "$A/wide.plan.json" audit-wide "bulletin=$A/bulletin.csv" "supplement=$A/supplement.json"
python -B "$S/scripts/wide.py" check audit-wide --plan "$A/wide.plan.json" --table "bulletin=$A/bulletin.csv" --table "supplement=$A/supplement.json"
```

The nine source rows contain 27 measurement cells. Follow the nine usable observations in `audit/clean.json` back to `cells.jsonl` by matching `source`. Look up `representative` to find their other copies. All four values in the loss column are missing, with one also excluded by QC. See the separate counts in `columns.json`. A successful replay establishes consistency with the chosen mapping. A subject expert still needs to verify that mapping against the codebook.

## Inspect the evidence

```sh
python -B skills/measure-ledger/scripts/ledger.py run skills/measure-ledger/assets/grid.csv skills/measure-ledger/assets/grid.rules.json audit-example
python -B skills/measure-ledger/scripts/ledger.py check audit-example --table skills/measure-ledger/assets/grid.csv --rules skills/measure-ledger/assets/grid.rules.json
```

- `clean.json` contains six usable rows. Display values are text to preserve precision. The `exact` field holds a rational number as a string.
- `ledger.jsonl` includes all 18 observations, the input values, source locations and decisions. Only rows marked `keep` enter the cleaned table.
- `groups.json` records representatives and disputed groups. `report.json` separates final decisions from issue counts. An observation can have several issues.
- Each new destination contains the input bytes, rules, a code snapshot and a manifest. Keep the folder private. Use the installed checker to compare it with independent copies of the table and policy.

To adapt the [sample rules](skills/measure-ledger/assets/grid.rules.json), name the actual grouping columns in `keys`, and specify the metric, value and unit columns. Set one target unit per metric. Each source unit maps to a factor or a pair `[factor, offset]`. Numeric strings may be exact fractions. Supply explicit missing tokens, range actions and QC mappings. Unsupported values go to review. The code does not infer a population, impute data or prove the source is correct.

Use `ledger.py` for one observation per row and `wide.py` for multiple scalar columns in CSV, TSV or JSON record arrays. Use a separate adapter for compound cells. Keep the original document and the coordinates of every extracted value. Read the [field guide](skills/measure-ledger/references/rules.md) for details. Generate a new destination for a fresh run. Review pending observations even after a successful integrity check.

## When a join reverses a comparison

[Join Audit](skills/join-audit/SKILL.md) traces measurements through a lookup, grouped estimates, a chart and a final JSON claim. One meter had three inspections. Repeating each measurement for every inspection makes the Pilot mean **15 Wh**, above Control at **14 Wh**. Counting each measurement once puts Pilot at **13 Wh**. Both estimates use the same six eligible runs.

![Six measurements. Only Pilot moves when repeated lookup matches count.](docs/join-audit.svg)

```sh
python -B skills/join-audit/scripts/study.py demo join-example
python -B skills/join-audit/scripts/study.py verify join-example --original skills/join-audit/assets/plan.json
```

Open `join-example/report.html` locally. Follow record 2 to lookup records 2, 3 and 4. Choose the unit of analysis from the question. The scripts handle local CSV, TSV and SQLite. For task-specific outputs, [verify selected JSON claims](skills/join-audit/references/handoff.md).

### Why did the average change when both exports contain 11 records?

The [wind tunnel example](skills/join-audit/assets/contrast.json) shows a rise of **1.292 N** in mean load across all valid records. Holding the sample fixed at seven unique pairs yields a mean revision of only **0.144 N**. Duplicate IDs, missing readings and records present in just one export change the composition of the two samples.

```sh
python -B skills/join-audit/scripts/study.py reconcile-demo wind-tunnel
python -B skills/join-audit/scripts/study.py verify wind-tunnel --original skills/join-audit/assets/contrast.json
```

Open `wind-tunnel/report.html` for the four means and their denominators. Follow a group number to `locators.jsonl` for the original lines or database references. Without a stable ID, [compare rows with their multiplicities](skills/join-audit/references/reconcile.md). Individual revisions remain unknown.

## Did the extractor lose a minus sign?

[Excerpt Check](skills/excerpt-check/SKILL.md) compares a measurement with an independently located source passage. In the [fictional page](skills/excerpt-check/assets/page4.txt#L7), panel C in the shade reads **−4 °C**.

| Extraction | In °C | Decision |
| --- | ---: | --- |
| E06 · 4.0 °C | 4.0 | Check the missing sign |
| E19 · 269.15 K | −4.0 | Keep the reading that matches the passage |

```sh
python -B skills/excerpt-check/scripts/excerpts.py demo excerpt-example
python -B skills/excerpt-check/scripts/excerpts.py verify skills/excerpt-check/assets/plan.json excerpt-example
python -B tests/compare_excerpts.py
```

Open `excerpt-example/report.html`. Expand E06 to see the original fields, then follow R00019. The 19 synthetic extractions yield eight retained measurements, three duplicate copies and eight rows to review. Six retained measurements match an independent passage. Two have a locator only.

The [example plan](skills/excerpt-check/assets/plan.json) controls field aliases, grouping keys, decimal conventions and rational unit conversions. Uncertainty widths scale without a temperature offset. A bound such as `<5` gets its own column. Use `measurements.json` for exact values and `ledger.jsonl` for the complete history.

### Which 460.0 belongs to this run?

In the [fictional coating table](skills/excerpt-check/assets/coating-source.csv), the first two flux readings use a decimal comma and the unit sits in the header. They convert to 460.041 and 460.042 W/m². Both display as 460.0. A review based on the rounded column alone would miss a swap.

```sh
python -B skills/excerpt-check/scripts/excerpts.py run skills/excerpt-check/assets/table-plan.json coating-example
python -B skills/excerpt-check/scripts/excerpts.py verify skills/excerpt-check/assets/table-plan.json coating-example
python -B tests/compare_excerpt_tables.py
```

Find C04 in `coating-example/report.html` to compare the two exact fractions. The [index](skills/excerpt-check/assets/table-index.json) names the row key and columns without supplying a single measurement. In this 29-row example, six records slated for review reached the statistics table with locator-only cleaning. Checking the independent original caught all six. [Map output fields](skills/excerpt-check/assets/table-handoff.json) to prepare an intermediate array and verify it after assembly.

## How many independent samples are in 128 readings?

In the [Unit of Analysis](skills/unit-of-analysis/SKILL.md) example, each device contributes eight readings. Treating the readings as independent yields a nominal 95% interval of [0.305, 0.895] mV. The device-level interval is [−0.359, 1.559] mV, with eight devices per arm. Both analyses estimate a difference of 0.60 mV. Doubling every technical reading leaves the device-level result unchanged.

This extension uses NumPy and SciPy, with openpyxl for spreadsheets. See the [environment and input guide](skills/unit-of-analysis/references/input.md) and [statistical conventions](skills/unit-of-analysis/references/methods.md). The other three tools still work with the standard library.

```sh
python -B skills/unit-of-analysis/scripts/units.py demo unit-example
python -B skills/unit-of-analysis/scripts/units.py verify skills/unit-of-analysis/assets/calibration.json unit-example
python -B skills/unit-of-analysis/scripts/compare_example.py
```

Open `unit-example/report.html` offline. Follow each device back to the source rows in `units.csv` and `decisions.csv`. The example uses fictional data and includes an intentionally invalid comparison to illustrate pseudoreplication.

## Development

```sh
python -B -m unittest discover -s tests -v
```

For reports, include a small synthetic table, its dictionary and the expected outcome. Never attach private data or session logs. Developed with AI assistance. [MIT license](LICENSE) · [中文](README.md)
