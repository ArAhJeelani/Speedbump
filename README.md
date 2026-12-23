# SpeedBump

A quantitative trading research platform in Python. Its goal is to find out which
algorithmic trading strategies were historically profitable, under what market
conditions, and why, with research that anyone can reproduce.

**Status:** Phase 1, the historical market data foundation, is complete. Phase 0, a
continuous limit order book exchange simulator, is kept and still tested (see
[docs/EXCHANGE.md](docs/EXCHANGE.md)). No strategy has been tested yet, so **this
repository contains no profitability results**.

## Setup

Python 3.12 or newer. The runtime uses only the standard library.

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
pip install -e ".[dev]"
```

## Quick start (runs as-is, no downloads)

```bash
# 1. Generate a seeded synthetic dataset. It is clearly labelled SYNTHETIC and is only
#    for testing the pipeline: it is not market data.
python -m speedbump data synth --seed 7 --days 1000

# 2. Inspect it: provenance, date range, returns, gaps, checksum
python -m speedbump data stats data/processed/SYN-RANDOM.csv

# 3. Verify it has not been altered since it was saved
python -m speedbump data verify data/processed/SYN-RANDOM.csv

# 4. Show the chronological 60/20/20 research split
python -m speedbump data split data/processed/SYN-RANDOM.csv

# 5. See what validation catches (a hand-made file with deliberate errors; exits 1)
python -m speedbump data validate examples/invalid_prices.csv --format generic

# List the supported CSV formats and what each provider documents about adjustment
python -m speedbump data formats
```

With seed 7 the synthetic dataset has 1000 bars, runs from 2020-01-01 to 2023-10-31,
and has checksum `d93a1637329ade840f22f68d534746c783985dd0c100d549fdfa657bead0e7c0` on
every machine. A test checks that exact value.

## Importing real historical data

SpeedBump imports daily OHLCV data from CSV files that you download yourself, from a
provider whose terms you have accepted:

```bash
# Tiingo end-of-day CSV, using the split- and dividend-adjusted columns
python -m speedbump data import data/raw/AAPL.csv --symbol AAPL --format tiingo-adjusted \
    --start 2010-01-01 --end 2024-12-31 --retrieved-on 2026-12-20

# Any CSV with date,open,high,low,close,volume columns: provenance must be stated
python -m speedbump data import data/raw/SPY.csv --symbol SPY --format generic \
    --source "my-provider" --adjustment split_adjusted
```

An import either saves `data/processed/<SYMBOL>.csv` and `<SYMBOL>.meta.json`, or
refuses, listing **every** invalid row, and saves nothing. Once saved, datasets are read
offline and checked against their SHA-256 checksum every time they are loaded.
Missing data is never filled in with synthetic data.

`data/` is git-ignored on purpose. Provider terms generally forbid redistributing their
data, so datasets stay on your machine.

### Choosing a data provider (checked December 2026)

I checked providers' own documentation and terms before integrating any of them:

| Provider | Free history | Can you keep data offline? | Adjustment (documented) |
|---|---|---|---|
| Tiingo, free Starter plan | 30+ years of daily data | **No.** ToS §1.6(a): Starter users "may not write, save, archive, back up, or otherwise retain Tiingo Data in any persistent or durable storage" | Raw fields, plus `adj*` fields adjusted for splits **and** dividends (CRSP method) |
| Alpha Vantage, free key | **Only the latest 100 days.** `outputsize=full` is premium; 25 requests/day | Not verified (the terms PDF could not be read) | `TIME_SERIES_DAILY` is raw (as-traded); the adjusted endpoint is premium |
| Stooq | The CSV link now returns a JavaScript browser check, so it can't be scripted | Not verified | Not verified |

None of the free options I could verify offers long history *and* allows offline
storage, so **no provider is hard-wired in**. The importer is provider-agnostic and
records provenance. Pick a provider and plan whose terms allow your use, then import
its CSV with the matching `--format`. The Tiingo and Alpha Vantage column names come
from their documentation, but neither preset has been tested against a live download.

## What Phase 1 provides

| Feature | Where |
|---|---|
| Typed models: `Bar`, `MarketDataset`, `DatasetMetadata`, `ValidationResult`, `Partition`, `ResearchSplit` | `src/speedbump/data/models.py` |
| CSV import with provider presets, a date-range filter, and strict validation | `src/speedbump/data/importer.py` |
| Save and load offline, with a checksum check on every load | `src/speedbump/data/storage.py` |
| Chronological 60/20/20 split (no random split exists) | `src/speedbump/data/partition.py` |
| Seeded synthetic generator using no floats, so output is identical on every OS | `src/speedbump/data/synthetic.py` |
| Summary statistics, including gaps that may be missing data | `src/speedbump/data/stats.py` |
| `speedbump data import / synth / validate / verify / stats / split / formats` | `src/speedbump/data/cli.py` |

**Validation catches:**
- missing values;
- malformed or impossible dates (`2024-02-30`, `02/01/2024`, `20240102`);
- non-numeric, NaN, infinite, zero or negative prices;
- negative volume;
- high below open, close or low, and low above open or close;
- exact and conflicting duplicate dates;
- missing columns;
- files that aren't UTF-8.

Rows that are out of order are sorted, with a warning.

The design, data flow and complexity analysis are in
[docs/PHASE1.md](docs/PHASE1.md).

## Measured performance

```bash
python scripts/bench_data.py
```

On the author's Windows laptop (Python 3.13), loading a 10,000-bar dataset took a median
of 218–248 ms over 7 runs across two invocations. That covers parsing, validating every
row and verifying the checksum, so about 40,000–46,000 bars per second. 10,000 bars is
about 40 years of trading days. Expect different numbers on other machines.

## Checks

```bash
ruff check .
mypy --strict src
pytest
```

GitHub Actions runs all three on Python 3.12, 3.13 and 3.14 (`.github/workflows/ci.yml`).

## Roadmap

1. ~~Phase 0: exchange simulator~~ (kept in the repo, see [docs/EXCHANGE.md](docs/EXCHANGE.md))
2. ~~Phase 1: historical market data foundation~~
3. **Phase 2:** a custom event-driven backtesting engine that consumes `ResearchSplit`
4. Later: strategies, evaluation on the held-out test set, and analysis of market regimes

All results will describe historical data under stated assumptions, not future
performance. Synthetic data is never used as evidence of profitability.
