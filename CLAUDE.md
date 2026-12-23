# SpeedBump: rules for working on this project

SpeedBump is a quantitative trading research platform: which algorithmic strategies were
historically profitable, under what conditions, and why. It is a portfolio project
(deadline 2027-01-11). Its owner must be able to explain every line in an interview, so
simple and readable beats clever.

## Commands (run all three before every commit)
```
.venv\Scripts\ruff check .
.venv\Scripts\mypy --strict src
.venv\Scripts\python -m pytest
```
Data: `python -m speedbump data {import,synth,validate,verify,stats,split,formats}`
Benchmark: `python scripts/bench_data.py`
Phase 0: `python -m speedbump demo --seed 42 --orders 200`, `python -m speedbump gui`

## Hard rules
- Python 3.12+, `src/` layout, full type hints, `mypy --strict` clean. Python-first; C++
  only if truly needed (the owner allows it, but keep it minimal). None is used so far.
- Runtime code uses the standard library only. Dev tools: pytest, hypothesis, ruff, mypy.
- Never floats for prices. Exchange (`book.py`) prices are integer cents; market data
  prices and volumes are `Decimal` (adjusted prices need more than 2 decimals).
- The exchange engine never reads the system clock or uses randomness. Benchmarks may.
- All randomness comes from an explicit seed via a private `random.Random(seed)`.
  Same arguments + same seed = byte-identical output. The synthetic generator uses no
  float math, so its checksum is identical on every OS (a golden test pins it).
- Never silently replace missing or unavailable real data with synthetic data.
  Synthetic datasets must have source `synthetic`, a `SYN-` symbol, `is_synthetic=True`.
- Never present synthetic results as evidence of real-world profitability.
- Never fabricate benchmarks, profitability results, or test results. Every number in
  docs must come from a command in this repo.
- Never weaken, skip, or delete a test to make it pass. Fix the code or ask.
- Respect data provider terms: `/data/` is git-ignored; never commit downloaded data.
- Comments explain *why*, not *what*. No unused abstractions, web app, or database.
- Small local commits with clear messages. Do not push.

## Phases
- Phase 0 (done, kept): continuous limit order book, generator, terminal demo, GUI.
- Phase 1 (done): historical market data foundation (`src/speedbump/data/`).
- Phase 2 (next, not started): custom event-driven backtesting engine consuming
  `ResearchSplit`. Do not start without the owner's go-ahead.

## Layout
- `src/speedbump/data/models.py`: Bar, DatasetMetadata, MarketDataset, ValidationResult,
  Partition, ResearchSplit, canonical text + checksum, build_dataset (the only constructor)
- `src/speedbump/data/importer.py`: CSV formats, strict row validation, import_csv
- `src/speedbump/data/storage.py`: save/load CSV + .meta.json, verify_dataset
- `src/speedbump/data/partition.py`: chronological_split (no random splitting, ever)
- `src/speedbump/data/synthetic.py`, `stats.py`, `cli.py`
- `src/speedbump/{orders,book,generator,demo,session,gui,cli}.py`: Phase 0 exchange
  (GUI tests share one Tk root; many Tk() roots in one process is flaky on Windows)
- `tests/test_data_*.py`: Phase 1 tests; `tests/data_helpers.py`: shared fixtures
- `docs/PHASE1.md`: Phase 1 design doc; `docs/EXCHANGE.md`, `docs/LEARN.md`: Phase 0
