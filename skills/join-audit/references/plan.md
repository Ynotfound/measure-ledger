# The analysis plan

The plan is strict UTF-8 JSON. Use an object, keep each key unique and omit optional fields that do not apply. The [meter example](../assets/plan.json) documents a two-source job. Here is a different, invented task.

```json
{
  "title": "Sensor drift by room",
  "data": {"path": "lab.sqlite", "table": "runs", "grain": ["serial", "cycle"]},
  "lookup": {
    "path": "rooms.tsv",
    "on": {"site": "site_code", "room": "id"},
    "equal": "hold"
  },
  "group": "wing",
  "metrics": {
    "change": {"unit": "mV", "unit_field": "basis", "scale": {"mV": 1, "V": 1000}},
    "duration": {"unit": "s", "range": [0, null], "missing": ["999999"]}
  },
  "trim": true,
  "missing": ["NA"],
  "digits": 3
}
```

Record why every rule is justified. The range and sentinel here are local examples. Apply neither to an unfamiliar dataset without a source.

## Field dictionary

| Key | Meaning |
| --- | --- |
| `data.path` | Local CSV or TSV, or a closed SQLite database with `table`. The path is resolved from the plan. |
| `data.grain` | Optional set of columns that must jointly identify a measurement. Hold every row of an ambiguous key, even exact copies. When omitted or empty, every record is a separate observation. |
| `lookup` | Optional second source. Each lookup key must imply one usable category. The lookup supplies only the grouping label. |
| `lookup.on` | A nonempty object. Each measurement field maps to one distinct lookup field. Exact strings, with optional trim. `01` and `1` stay distinct. A missing key never matches. |
| `lookup.equal` | Default `hold`. Choose `fold` only if repeated rows stating the same category may count once **for the category alone**. Disagreement or a missing label holds the entire key in either mode. |
| `group` | One column from the lookup when present, otherwise from the data. A direct study without a group uses the single stratum `All`. |
| `metrics` | One to twelve numeric data columns. Each has a required `unit`. Use an explicit descriptive unit for counts or ratios. Settings and eligible sets are per column. |
| `unit_field`, `scale` | Set both for varying unit codes. Multiply by the corresponding positive factor between 1e−18 and 1e18. Include an explicit factor of 1 when the base unit occurs. Missing or unknown codes are held. No offsets. |
| `range` | Optional [low, high] in target units. Limits are inclusive. Use null for an open end. Check after conversion. |
| `missing` | Global list of literal strings for keys, groups, units and measurements. Metric-specific lists apply only to that column. Empty string and SQL NULL are always absent. |
| `trim` | Default false. When true remove leading and trailing whitespace from cells before exact matching. Specify the trimmed form of tokens. Never removes leading zeros. |
| `digits` | 0–10 decimal places for ordinary display, default 3. Very small nonzero values may display in scientific notation. Means and order changes are computed before display rounding. |
| `title` | Optional heading. Avoid identifying details in shared labels. |

## Computation

1. Snapshot all records. For delimited text, keep cell strings, the original file digest and the logical digest. For SQLite, read one ordinary table in binary order by all non-generated columns. Convert finite values using their Python text representation, preserving null. Ties of indistinguishable rows have no original source order. The digest covers the selected logical projection. Keep the supplied database separately when byte-level evidence matters.
2. Count identities and group the lookup by key. Every data record receives one mapping status and one disposition per metric. Reasons have precedence. An incomplete or repeated identity takes priority, then the mapping, then the measurement. `parse` still reports numeric problems when `route` records an earlier hold. Trace the full overlap before summing reasons.
3. Parse finite signed decimals and ordinary powers of ten. Exclude unsupported syntax. For precise constants use decimal strings in the plan. Numeric JSON literals use Python JSON decoding. Preserve exact fractions after multiplicative conversion. Output `standardized` records the exact result even for out-of-range values.
4. For each eligible observation i let xᵢ be the value and wᵢ its number of matching lookup rows. Ordinary mean = Σxᵢ/n. Repeated mean = Σ(wᵢxᵢ)/Σwᵢ. No lookup means wᵢ = 1. `mean_change` is repeated minus ordinary. `changes` lists sign reversals and new or broken ties for every group pair with data. `gap` is ordinary group a minus group b. No multiple-testing claim is made.
5. Quartiles interpolate at zero-based (n−1)p. SD uses n−1, with null for n below two. Most statistics have exact fractions under `exact`. Numeric JSON mirrors are binary64. SD is approximate. `raw_pairs` includes every non-missing-key match before quality holds. `excess_copies` sums max(wᵢ−1,0) at that stage. These differ from `expanded_n` on a retained group. Unreferenced lookup rows have a complete key but no referencing measurement. Keyless lookup rows are counted separately.

## Boundaries

Read immutable local UTF-8 tables, optionally with BOM. CSV uses comma. TSV uses a tab. Both use double quotes and a single header. Row numbers start at the first data record, even with multiline fields. Save raw originals separately.

Use SQLite 3.33 or newer, ordinary tables and a closed copy. Views, virtual tables, BLOB cells and active journals are outside this path. Generated fields are omitted. Use a documented projection if column representation affects the result.

Limit a snapshot to 50,000 records, 128 columns, two million cells and 32 MiB of cell text. The delimited file itself must fit 32 MiB. Limit each cell to 16,384 characters. Use printable group labels up to 180 characters, at most 60 groups. Metric names and plan labels have a 160-character limit. Decimal strings have at most 64 characters and exponents in the supported range of the parser. Split a larger task only if combining sufficient statistics preserves the requested estimand. Never average chunk means without their weights.
