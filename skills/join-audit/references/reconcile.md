# Are the exports interchangeable?

Use this comparison when two files are intended to describe the **same** observations or two revisions of a dataset. If the second table supplies labels instead, use the [lookup plan](plan.md). If the task defines a preferred source, keep that source as the authority and report discrepancies separately. Never append two supposed copies to increase the sample size.

## Declare the observation and the units

Read the dictionary and both headers. Inspect the database and the selected table first. Use an ordinary, closed SQLite copy. CSV and TSV use UTF-8 with a header. Each field name on the left maps to exactly one distinct field on the right. Choose a stable observation key such as specimen and visit together. A new export sequence or an unexplained row order is a poor identity.

```json
{
  "mode": "reconcile",
  "left": {"path": "bench.csv"},
  "right": {"path": "study.sqlite", "table": "load_cells"},
  "key": {"specimen": "piece", "round": "visit"},
  "fields": {
    "arm": "treatment",
    "force": {"right": "millinewtons", "unit": "N", "right_scale": "0.001", "atol": "0.01"}
  },
  "missing": ["NA"]
}
```

The example assumes the dictionary defines a conversion from millinewtons and allows an absolute discrepancy of 0.01 newtons. Otherwise use the appropriate factor and leave the tolerance at its default of zero. These settings describe the data and must have a source.

- `key` compares exact strings. Leading zeroes, spaces and case matter. SQL NULL, empty values, all-whitespace keys and declared missing markers cannot establish identity. One empty part holds the whole key. A repeated key on either side holds every record with that key, including a lone match on the other side.
- `fields` is the projection under review. A string names an exact text field. A numeric field names the right column and target unit. The positive `left_scale` and `right_scale` factors default to one. Use decimal strings when the written precision matters. Conversion is multiplicative with a constant unit per column. Handle changing units, offsets and domain-specific filtering separately, retaining the source values and rule table.
- Numeric comparisons use exact fractions of the accepted decimal strings. SQLite floats are compared via their Python decimal representations. Precision already lost in storage cannot be recovered. Tolerance is inclusive, in the common unit. It only classifies discrepancies. It never alters a measurement.
- SQL NULL, empty fields and explicit missing markers are unresolved. Even two missing values provide no measurement evidence. An unparseable number is invalid. Other fields of an unambiguous pair can still be compared.
- **Without a reliable key**, omit `key` entirely. Compare the multiset of complete projected rows with zero tolerance. For each normalized tuple, count the smaller multiplicity as common. Extra copies count on the side that has more. Example values A, A, B and B, B, A have only two occurrences in common. Do not infer individual changes or join by position.
- `digits` controls display from 0 through 10 decimal places. It never decides a match. `title` is optional. Use relative paths from the plan when possible.

## Produce a replayable result

```sh
python -B "$S/scripts/study.py" run reconciliation.json check-1
python -B "$S/scripts/study.py" verify check-1 --original reconciliation.json
```

Check `summary.json` and `report.html`. A successful command means the comparison ran. It can legitimately report a discrepancy. `sources` records selected and omitted columns, row counts and snapshot digests. Conclusions apply only to this projection. Examine any omitted columns before claiming equivalence. The SQLite snapshot describes column values ordered by all selected source columns. It does not describe database bytes, indexes or constraints.

Use `groups.jsonl` for the complete ledger. Its one-based left and right row numbers refer to `left.json` and `right.json`. Each row occurs in exactly one group. The accounting totals must separately recover the row counts of the two sources. A keyed group with multiple issues is counted once, with a confirmed revision taking precedence over an unresolved field, then a within-tolerance difference. The field details retain simultaneous issues. In multiset mode a group's common count is a number of occurrences, never a guessed pairing.

Report `empty_source` and `needs_review` before interpreting `different`, `within_tolerance` or `equal`. A review state can coexist with known changes. Identify both. An empty table never certifies equivalence. Attribute a disagreement to a specific record only when the key is unambiguous.

## Find the original observations

The snapshot positions are **not** database rowids or file line numbers. Read `locators.jsonl` alongside `groups.jsonl`. Each line links a single source record to its group, the group finding, its side and its one-based snapshot position. To retrieve the original cells from a saved snapshot use `rows[record - 1]`. Choose the snapshot named by `side`. Keep this index private when it can identify a subject.

- For CSV and TSV use `lines`, the inclusive range in the original source, counting from one with the header. A field that contains newlines can occupy several lines.
- For SQLite, use the table in the plan and `rowid_alias` in the saved snapshot when `rowid` is present. Bind the decimal string as a 64-bit integer. The alias avoids user columns with the same name. The number applies to this file at capture time. Repacking or rewriting the database can change it.
- When a rowid is unavailable, match the recorded `primary_key` values in the order of the snapshot's `primary_key` column names. The parallel `types` array distinguishes Python `int`, `float` and `str` representations. If `snapshot_only` is true, no stable source locator is available. Preserve that uncertainty. Never infer a unique identifier from the sort position.
- To see every member of group 4 in an authorized local directory, run the following from its report folder. Replace 4 with the actual group. This does not modify the source.

```python
from pathlib import Path
import json
for line in Path("locators.jsonl").read_text("utf-8").splitlines():
    row = json.loads(line)
    if row["group"] == 4:
        print(row)
```

In keyed mode, `changed` includes revised pairs **and** groups found only on one side. Report `change_counts.revised`, `left_only` and `right_only` separately. Each revised pair counts once, even when multiple fields disagree. In multiset mode, `changed` counts surplus copies on either side. The lines point to all occurrences. There is no way to tell which identical copy is surplus. Never attribute revisions to individuals in this mode.

## Identify the source of a mean difference

Let A and D be the left and right means of every valid record in one numeric field. They include repeats. Let B and C be the means on just the unique keys with a valid value on each side for that field. A missing text label in a different field does not remove a measured value. Report all four denominators and units. The two paired means share one denominator.

The right minus left difference D − A equals (B − A) + (C − B) + (D − C). Only C − B compares precisely the same records. The outer two terms describe the shift in membership and weighting. They include the effect of missing values, excluded keys and duplicates. They cannot establish causes or population effects. If either source has no usable value, its mean and the overall gap are null. With no pairs the middle terms are unavailable even when the two overall means exist.

`fields.<column>.means` contains exact fractional strings or null. For the final answer, copy the required units and precision into the requested output contract. For example, to check a three-place number in a field named `revision`, a links file for [claims.py](handoff.md) could contain

```json
[{"target":["revision"], "metric":"force", "stat":"paired_revision", "round":3}]
```

Supported metric statistics include `paired_n`, `left_mean`, `right_mean`, `paired_left`, `paired_right`, `gap`, `left_composition`, `paired_revision` and `right_composition`. Global counts use `groups`, `exact`, `within_tolerance`, `changed`, `left_only`, `right_only`, `unpaired_for_review` or `unresolved_pair_cells` without a metric. In keyed mode `revised` is also available. Check at least one agreement and one discrepancy, where available, against source records by hand or by an independent calculation.

## Limits and recovery

The [source limits](plan.md) apply, with a maximum of 200,000 projected cells per side including key columns. The command reads tables in memory. It does not infer keys, adjudicate the correct version, perform fuzzy matching or automatically remove a suspect row. Keep raw snapshots and plans local unless authorized to share them. If a plan is wrong, correct the plan and run in a new folder. For a verified checkpoint with missing derived files, use `study.py rebuild check-1 restored`. A changed source needs a fresh run. Use the matching published version when verifying an older report.
