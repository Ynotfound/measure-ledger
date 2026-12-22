# From original question to delivery

## When the table plan fits

Write a note with the actual measured quantity, eligible population, sampling unit, links between tables, definition of missing values, inclusion/exclusion priority, denominator, units and rounding. For joined data, show one example of an unmatched key and a repeated key if present. Every rule must have a source or be identified as an assumption.

- `data.json` and optional `lookup.json` contain full logical snapshots. `plan.json` is the rule set. `code/` contains the scripts used for computation. `checkpoint.json` records digests of those inputs. The study directory includes local paths from the plan, so use portable paths and an authorized location.
- `summary.json` is the numerical source for the report. Join `rows.jsonl` to `mapping.json` by the integer `bucket` and map the reported record IDs to `rows[id-1]` in each snapshot. A structural hold can coexist with an out-of-range or missing cell.
- `run.json` lists stage order, input sizes and per-metric [kept, held] counts. `manifest.json` inventories managed outputs. Artifacts outside that list are not verified.
- `report.html` is a static, offline preview. SVGs are editable. For additional editable diagrams or office documents, render actual PNG or PDF previews when required. Inspect for clipped labels and recheck the signs of differences.
- `complete` means all records were usable with no review flags. `review` requires an explanation of unmatched, unused, folded or held records. `empty` means there are no usable estimates. All three are valid calculation states. The calling agent must decide whether its task is answered.

## Adapt to the requested analysis

1. For multiple sheets, transposed tables, calendar intervals, affine unit changes, aliases, versions or joins on time ranges, preserve raw inputs and save a short explicit adapter. Emit the source file, sheet/table, original column and row or stable key for each resulting cell. Disambiguate overlapping ranges, daylight saving, repeated measures and ties with documented rules. Avoid implicit numeric identifier casts. Keep review cases separate.
2. For database questions, inspect actual tables, constraints, nulls, distinct keys and raw join counts. Use a read-only copy, explicit projections and bound filters. Record SQL text, parameters and input versions. Check cardinality both before and after filtering. Count unmatched keys from both sides. Compare one aggregate by a separate path, for instance a Python grouping of the original rows against SQL with independently checked filters. Save failed queries and their effects separately from an empty successful result.
3. Match the estimand. For paired questions align complete pairs by an explicit ID and analyze within-pair changes. For repeated observations consider entity-level summaries, blocked comparisons or clustered uncertainty as appropriate. For proportions retain numerator and denominator. For rates check exposure and zero denominators. For inference explain independence, scale, distribution, missingness, sample size, multiplicity, confounding, effect size and interval assumptions. Use available, validated statistical software and save its version. Decline unsupported inference. A descriptive comparison cannot establish causation.
4. If the requested artifact is a model, correlation, scatterplot, time series, fitted curve or another statistic, calculate it separately from the documented eligible data. Preserve the split, feature schema, seeds and evaluation rules as relevant. Label axis units, scale, grouping, n and interval type. Match the requested rounding only at the end. Return editable artifacts and any requested previews.
5. Count the rows at each transformation. Show the difference between the input, eligible and missing populations. Report quality problems even when they leave the rounded estimate unchanged. Reconcile the final response with the exact same data and definitions.

## Check the last copy of the numbers

Suppose the requested JSON includes an array `arms` with a chosen group's mean in `arms[0].power` and an input count `total_rows`. Here is a links file for an illustrative task.

```json
[
  {"target": ["arms", 0, "power"], "metric": "power", "group": "East", "stat": "mean", "round": 2},
  {"target": ["total_rows"], "stat": "total"}
]
```

Use the actual keys and group names from the files. Numeric array indices are zero-based. Aim to link all reported numeric claims that have a direct counterpart. Do not change a requested schema just to fit a link.

```sh
python -B "$S/scripts/claims.py" report-1 result.json links.json --case /input/case.json
```

The program first recomputes the managed report. It compares only linked numeric fields, including explicit nulls for unavailable estimates. Add `--case` only for a case with a matching top-level `case_id`. Use `round` from 0–12 for decimal half-to-even rounding of exact statistics. Without it, compare to the JSON numeric representation. Strings, booleans, negative indices, duplicate targets and missing keys fail. It emits failing link numbers. Exit 0 means all declared claims matched. Exit 1 reports mismatches. Exit 2 means the check itself could not run.

Choose a group statistic `n`, `mean`, `median`, `sum`, `sample_sd`, `q1`, `q3`, `min`, `max`, `expanded_n`, `expanded_mean` or `mean_change`. Use `kept` or `held` with a metric alone. Use a top-level count such as `total`, `kept_all`, `kept_any`, `held_all`, `raw_pairs` or `excess_copies` without a metric or group. Validate other artifacts, nonnumeric claims, nested schema, assignment of groups to paths, units and required fields separately.

## Recover safely

A nonzero study command returns a machine-readable error. Correct the underlying field, plan, data availability or permissions in a fresh run. Never create substitutes for missing evidence. A valid checkpoint can restore lost reports without rereading external sources.

```sh
python -B "$S/scripts/study.py" rebuild report-1 report-2
python -B "$S/scripts/study.py" verify report-2
```

Use the same trusted code version. A checkpoint is an integrity aid for accidental edits. Keep a separate trusted original for authenticity. Do not execute a script copied from an untrusted report. Re-run the analysis from fresh sources whenever the plan, source, meaning or code changes.
