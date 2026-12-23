# SpeedBump: rules for working on this project

SpeedBump is a portfolio project: an exchange simulator in pure Python. Its owner must
be able to explain every line in an interview, so simple and readable beats clever.

## Commands (run all three before every commit)
```
.venv\Scripts\ruff check .
.venv\Scripts\mypy --strict src
.venv\Scripts\python -m pytest
```
Demo: `python -m speedbump demo --seed 42 --orders 200 [--delay 0.1]`
GUI:  `python -m speedbump gui`

## Hard rules
- Python 3.12+, `src/` layout, full type hints, `mypy --strict` clean.
- Runtime code uses the standard library only. Dev tools: pytest, hypothesis, ruff, mypy.
- Prices are integer cents. Never floats.
- The engine (`book.py`) never reads the system clock and never uses randomness.
- All randomness comes from an explicit seed via a private `random.Random(seed)`.
  Same arguments + same seed = byte-identical output.
- Never weaken, skip, or delete a test to make it pass. Fix the code or ask.
- Never claim performance or results that were not measured by a command in this repo.
- Comments explain *why*, not *what*.
- No unused abstractions, web app, or database.
- Small local commits with clear messages. Do not push.

## Current phase
Phase 0: continuous matching engine, seeded generator, terminal demo, tkinter GUI.
Not yet: batch auctions, trading agents, experiments, benchmarks (see README roadmap).

## Layout
- `src/speedbump/orders.py`: Order, Trade, Side, format_cents
- `src/speedbump/book.py`: OrderBook (matching engine)
- `src/speedbump/generator.py`: seeded random order flow
- `src/speedbump/demo.py`, `cli.py`, `__main__.py`: terminal demo
- `src/speedbump/session.py`: interactive session logic (no GUI code; tested headless)
- `src/speedbump/gui.py`: tkinter window; keep it a thin layer over Session.
  GUI tests share one Tk root (many Tk() roots in one process is flaky on Windows).
- `tests/`: unit tests (`test_book.py`) and Hypothesis properties (`test_properties.py`)
- `docs/LEARN.md`: study guide; keep it in sync when the engine changes
