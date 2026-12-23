# Phase 1: Historical market data foundation

Written for a first-year CS student who wants to understand, and explain in an
interview, every part of this phase.

## 1. What was built

Before testing a trading strategy, you need price data you can trust and reproduce.
Phase 1 is that foundation:

- **Import** daily OHLCV (open, high, low, close, volume) data from CSV files.
- **Validate** every row and refuse the whole file if anything is wrong.
- **Normalize** the data: sort it oldest first and give each number exactly one spelling.
- **Record provenance:** who produced the data, which file it came from, whether prices
  are adjusted, and whether it is real or synthetic.
- **Checksum** the dataset with SHA-256, so any later change can be detected.
- **Save and reload** offline as plain CSV plus JSON.
- **Split** the data chronologically into 60% train, 20% validation and 20% test.
- **Generate** seeded synthetic data for tests, labelled so it cannot be mistaken for
  real data.
- **Run all of this from the command line**: `speedbump data import | synth | validate |
  verify | stats | split | formats`.

## 2. How data flows

```
 provider CSV ──► import_csv() ──► parse_csv_text() ──► ValidationResult
 (you download)        │               │  per row: date? numbers? positive? OHLC ok?
                       │               │  whole file: duplicates? sorted?
                       │               ▼
                       │         tuple[Bar, ...]  (sorted, only if no errors)
                       ▼
                 build_dataset() ── computes start, end, count, SHA-256 checksum
                       │
                       ▼
                 MarketDataset(metadata, bars)
                       │
          save_dataset()│                                  generate_synthetic(seed)
                       ▼                                         │ (same path)
     data/processed/AAPL.csv + AAPL.meta.json  ◄──────────────────┘
                       │
          load_dataset()│  re-parses with the same validator, recomputes the checksum,
                       │  raises DatasetIntegrityError on any mismatch
                       ▼
             chronological_split() ──► ResearchSplit(train, validation, test)
                                                │
                                                ▼
                                    Phase 2: backtesting engine
```

There is exactly one way to create a dataset (`build_dataset`) and one validator
(`parse_csv_text`). Imports, synthetic data and reloads all go through them, so the same
rules apply everywhere.

## 3. Why each major decision was made

**Strict, all-or-nothing import.** If 3 rows out of 5,000 are bad, the import refuses
and lists all 3. The alternative, silently dropping or "fixing" rows, would make
research results depend on repairs nobody can see. Rows outside the requested date
range are skipped *before* their values are checked, so one bad row from 1985 doesn't
block a 2015–2024 study.

**`Decimal`, not `float` and not integer cents.** `float` cannot store 0.1 exactly, so
the same price could hash differently depending on rounding. Integer cents (used by the
Phase 0 exchange) cannot store adjusted prices such as `27.3456`. `Decimal` stores
exactly the digits the file contained.

**One canonical spelling per number.** `100.50`, `100.5` and `100.500` are the same
price. `format_decimal` writes all of them as `100.5`, so identical data always produces
identical bytes and an identical checksum, whichever provider or spreadsheet formatted
the file.

**What the checksum covers.** It covers the symbol, source, adjustment, the synthetic
flag and every bar. It does *not* cover the file path or the download date. So:
- the same data from a different folder gets the same checksum;
- relabelling synthetic data as real, or adjusted data as raw, changes the checksum,
  which `verify` and `load` detect.

**Provenance is required, never guessed.** The `generic` format refuses to import
without `--source` and `--adjustment`. A preset like `tiingo-adjusted` fills both in
from the provider's documentation and rejects a contradicting `--adjustment`.
`PriceAdjustment.UNKNOWN` exists so that a researcher can say "I don't know" honestly
instead of picking a wrong label.

**Synthetic data is unmistakable.** It must have source `synthetic`, a `SYN-` symbol and
`is_synthetic=True`; real data may use none of these. The rule is enforced in
`check_synthetic_label`, the label is part of the checksum, and every CLI command prints
a banner for synthetic datasets.

**No floats in the synthetic generator.** Functions like `math.exp` can differ in the
last bit between C libraries, so the same seed could give different prices on Windows
and Linux. Daily returns are whole basis points drawn with `random.randint`, and prices
are `Decimal`. That makes the output identical everywhere. A test pins the exact
checksum, and CI runs it on Linux while development happens on Windows.

**CSV + JSON on disk.** Both are human-readable, show clean diffs and open in any tool.
A database would add setup cost and nothing this phase needs.

**No provider downloader.** The free plans I checked either forbid offline storage
(Tiingo Starter), only return 100 days (Alpha Vantage), or block scripts (Stooq).
Hard-wiring one would either break their terms or be too limited for research. The
importer is provider-agnostic instead, with presets for documented formats.

## 4. Preventing research bias: leakage vs look-ahead

These are two different bugs, and Phase 1 only prevents the first.

**Partition leakage** happens when information from the test period ends up in
training. A random split causes it: training on 2023 and testing on 2021 means you've
tuned on the future. `chronological_split` prevents it:
- it slices one sorted tuple at two cut points, so train < validation < test in time;
- the partitions share no dates;
- no random split function exists to misuse.

Hypothesis tests check this for hundreds of dataset sizes and percentages.

**Strategy-level look-ahead bias** happens *inside* a backtest, when the decision for
day *t* uses data from day *t* or later that would not have been known yet. Examples:
- buying at the open using that day's close;
- a moving average that includes today's close when the trade happens today;
- using adjusted prices whose adjustment factors depend on dividends paid after day *t*.

A perfect chronological split does not stop any of these. Preventing them is Phase 2's
job: the event-driven engine will release bars one at a time, so a strategy only ever
sees the past.

**One more subtlety:** a strategy with a 50-day lookback that starts on the first
validation day needs 50 days of *training* data for its indicators. That is allowed
(it's the past), but the strategy must not be *fitted* on those days. "Purging" and
"embargo" gaps between partitions handle this more strictly; see limitations.

## 5. Python concepts used

| Concept | Where | Why it matters |
|---|---|---|
| `@dataclass(frozen=True, slots=True)` | `Bar`, `DatasetMetadata`, `Partition` | Generates `__init__`, `__eq__` and `__repr__`. `frozen` makes instances immutable, so data can't be changed by accident after validation. `slots` saves memory per bar. |
| `tuple[Bar, ...]` instead of `list` | `MarketDataset.bars` | Immutable, so a dataset can't change after its checksum was computed. |
| `StrEnum` | `PriceAdjustment` | A closed set of allowed labels. A typo is an error, not a new category, and values serialize as plain strings. |
| `decimal.Decimal` | all prices | Exact decimal arithmetic. |
| `hashlib.sha256` | `compute_checksum` | A cryptographic hash: changing any single character changes the output completely. |
| `csv.reader` | importer | Handles quoting and commas inside fields correctly, unlike `line.split(",")`. |
| `dict` lookups | duplicate detection, column mapping | O(1) average lookup. |
| `itertools.pairwise` | order checks, returns, gaps | Iterates over (day *t*, day *t+1*) pairs without index arithmetic. |
| `match` statement | CLI dispatch | Readable branching on the subcommand name. |
| `random.Random(seed)` | synthetic generator | A private generator: no hidden global state, the same seed gives the same output. |

## 6. Time complexity

n = number of rows or bars.

| Operation | Cost | Why |
|---|---|---|
| Parse and validate a file | O(n log n) | O(n) per-row checks, plus sorting by date |
| Duplicate detection | O(n) | One pass with a `dict` keyed by date (comparing every pair would be O(n²)) |
| Checksum | O(n) | Build the canonical text once, then hash it |
| Save | O(n) | Verify, then write each bar once |
| Load | O(n log n) | Re-runs validation (which sorts), then the checksum |
| Chronological split | O(n) | Slicing copies references to bars; only O(1) arithmetic picks the cut points |
| Stats | O(n) | Single passes for min, max, mean, standard deviation and gaps |
| Synthetic generation | O(n) | A constant amount of work per day |

Measured with `python scripts/bench_data.py` on one Windows laptop: loading 10,000 bars
(parse, validate and verify) took a median of 218–248 ms, about 40k–46k bars per second.

## 7. Known limitations

- **No live provider integration.** Data must be downloaded manually. The Tiingo and
  Alpha Vantage presets come from documentation and have not been tested against a real
  download, so a header-name mismatch would show up as a clear "missing column" error.
- **Daily bars only.** No intraday data, time zones or exchange calendars.
- **Holidays are not modelled.** Stats flag gaps longer than 4 calendar days as
  *possibly* missing data, but cannot tell a holiday week from a hole in the data.
- **One symbol per dataset**, and no survivorship-bias handling: delisted companies are
  only included if you import them.
- **Adjusted prices carry hidden look-ahead.** Back-adjusted series are computed with
  knowledge of later splits and dividends. They are fine for returns, but not for
  questions like "was the price above $100 that day?". Raw prices are available for
  those questions.
- **No purge or embargo gap** between partitions yet.
- **`Decimal` is slower than `float`.** About 40k bars per second for load and verify is
  plenty for daily data. Phase 2 may convert to `float` for heavy numeric work after
  validation.
- **Strict import is all-or-nothing.** A provider file with one bad row must be fixed or
  filtered by date range before it can be imported.

## 8. How Phase 2 will use this

```python
from pathlib import Path
from speedbump.data.storage import load_dataset
from speedbump.data.partition import chronological_split

dataset = load_dataset(Path("data/processed/AAPL.csv"))  # raises if tampered
split = chronological_split(dataset)
# Develop strategies on split.train, tune on split.validation,
# and touch split.test exactly once at the end.
# Record split.dataset_checksum with every result, so each number can be traced
# back to the exact data that produced it.
```

The event-driven engine will feed `Bar` objects to strategies one at a time, oldest
first. Because bars are immutable and their order is verified, the engine can rely on
the data instead of re-checking it.

## 9. Five interview questions

**1. Why not split time-series data randomly into train and test sets?**
Neighbouring days are correlated, and the future contains information about the past.
A random split puts later days in training and earlier days in testing, so the model is
evaluated on a period it has effectively seen. That inflates results. A chronological
split keeps every test day after every training day, which matches how the strategy
would really be used.

**2. How do you make sure identical data always gets an identical checksum?**
Normalize before hashing:
- sort rows by date;
- write every number in one canonical form (`Decimal.normalize()`, then fixed-point
  formatting, so `100.50` becomes `100.5`);
- use a fixed header and `\n` line endings;
- include only fields that change the data's meaning, not file paths or download dates.

Then hash the UTF-8 bytes with SHA-256. Tests check that reordered rows and differently
padded numbers produce the same checksum, and that any real change produces a different
one.

**3. Why use `Decimal` for prices instead of `float`?**
`float` is binary floating point: `0.1 + 0.2 == 0.30000000000000004`. Prices would pick
up tiny errors that change checksums and make comparisons unreliable. `Decimal` stores
base-10 digits exactly. The cost is speed, which doesn't matter for daily data at about
40,000 bars per second.

**4. How do you detect duplicate dates efficiently, and what's the complexity?**
Make one pass, keeping a `dict` that maps each date to the first row seen with it. A
date already in the dict is a duplicate, and comparing the two bars tells you whether
it's an exact or a conflicting duplicate. Dict lookup is O(1) on average, so the whole
check is O(n), versus O(n²) for comparing every pair of rows.

**5. Your chronological split prevents leakage. Does it prevent look-ahead bias?**
No. Leakage is about which *periods* end up in which partition. Look-ahead bias is about
which *information* a strategy uses when it decides on day *t*, such as acting at the
open on that day's close. Even a perfect split can't stop that. It's prevented by an
event-driven backtester that only gives the strategy bars up to day *t*, which is
exactly what Phase 2 builds.
