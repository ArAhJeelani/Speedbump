# SpeedBump

An exchange simulator in pure Python.

The long-term question: **do frequent batch auctions reduce the profits fast traders
make from speed alone, compared with continuous trading?** Before that question can be
asked, the exchange has to be correct. This is **Phase 0**: a continuous limit order book
with price-time priority, a seeded random order generator, and a terminal demo.

## Setup

Requires Python 3.12 or newer.

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
pip install -e ".[dev]"
```

## Demo

```bash
python -m speedbump demo --seed 42 --orders 200
python -m speedbump demo --seed 42 --orders 200 --delay 0.1   # watch it step by step
```

## Desktop interface

```bash
python -m speedbump gui
```

A window built with tkinter, which ships with Python, so there are still no runtime
dependencies. It contains:

- **New order**: choose a trader, buy or sell, limit or market, a quantity, and a price
  in dollars (for example `100.05`). Invalid input is shown in red and changes nothing.
- **Order book ladder**: the top 8 levels on each side, with asks above and bids below,
  meeting at the spread.
- **Trades**: every execution, newest first, with the buyer, the seller, and which side
  was the taker.
- **Resting orders**: every order waiting in the book. Select one or more, then press
  **Cancel selected**.
- **Random order flow**: load a seeded stream of orders (the same generator the demo
  uses), then **Step** through it one event at a time, or **Play** it at an adjustable
  delay. You can place your own orders in between.
- **Activity log and summary**: every event and its outcome, plus totals.

The window is a thin layer over `session.py`, which holds all the logic and is tested
without a display. Its controls are also tested by pressing them from code; in CI the
GUI tests run under a virtual display (xvfb).

## Terminal demo details

Without `--delay`, the demo prints the final book, the five most recent trades, and a
summary. With `--delay`, it redraws the screen after every event (order or cancel) and
pauses for that many seconds. The same seed always gives the same output.

## Checks

```bash
ruff check .
mypy --strict src
pytest
```

The same three run on every push in GitHub Actions (`.github/workflows/ci.yml`).

## What the engine does

- **Limit orders** trade against the opposite side while the price is acceptable. Any
  quantity left over waits in the book at the limit price.
- **Market orders** trade at any price. Any quantity left over is cancelled, never rested.
- **Priority:** the best price first, then the earliest arrival at that price.
- **Trade price** is always the resting order's price.
- **Cancel by order ID** returns the quantity removed, or 0 if the order is not resting.
- **Rejections:** non-positive or non-integer prices and quantities, invalid sides,
  non-integer IDs, and duplicate order IDs raise `OrderRejected`, and the book is left
  unchanged.

## Design choices

| Choice | Why |
|---|---|
| Prices are integer cents | Floats cannot represent most decimal prices exactly. Integers make matching and accounting exact. |
| `dict[price, deque]` for each side | The deque at each price is a FIFO queue, so time priority means "serve the front of the queue". |
| Heap of prices, with lazy deletion | Finds the best price without sorting. Price levels that become empty are skipped when they reach the top of the heap. |
| `order_id → order` map | A cancel finds its order directly instead of scanning the book. |
| Cancel removes the order from its deque, O(k) | Simpler than lazy cancellation. k is the number of orders at one price, which stays small here. |
| Cancelling an unknown or already-filled order returns 0 | A cancel that arrives after its order has filled is normal on real exchanges, not an error. |
| Order IDs can never be reused, even after a fill or cancel | Keeps trades and cancels unambiguous. A *rejected* order's ID was never accepted, so it can be reused. |
| No self-trade prevention | Not required yet. In the demo, a random trader can trade with themselves. |
| The engine has no clock and no randomness | Arrival order is the call order. This makes every run reproducible and easy to test. |
| GUI prices are typed in dollars but parsed as text, never as floats | `float("100.05") * 100` is `10004.999999999998`. Splitting the string gives exactly 10005. |
| GUI logic lives in `session.py`, not in the window code | The logic can be tested without a screen, and the window only redraws from state. |
| Loaded random flow gets order IDs after the ones already used | The generator numbers its orders from 1. Shifting them avoids duplicate-ID rejections when it is mixed with manual orders. |
| `--orders N` counts new orders | Cancels are extra events mixed in between them, so a run has more than N events. |
| The generator does not look at the book | It cancels orders it previously sent, and some of those have already filled. The demo reports these as "too late". |

Complexity of each operation (P = price levels on one side, k = orders at one price):

| Operation | Cost |
|---|---|
| Best bid or ask | O(1) when the top heap entry is live. Each stale entry is popped once, at O(log P). |
| Submit, joining an existing price level | O(1) + O(1) per resting order it trades against |
| Submit, opening a new price level | O(log P) + O(1) per resting order it trades against |
| Cancel | O(1) to find the order + O(k) to remove it from its queue |
| Top-n depth (used by the demo) | O(P log n) |

These are complexity bounds, not measurements. No benchmark has been run yet.

## Testing

- `tests/test_book.py`: one test per matching rule and edge case, including this worked
  example. Alice sells 60 @ $100, Bob sells 50 @ $101, Carol sells 30 @ $100, then Dave
  buys 100 with a $101 limit. Dave gets 60 from Alice @ $100, 30 from Carol @ $100, and
  10 from Bob @ $101, which leaves Bob with 40 resting.
- `tests/test_properties.py`: Hypothesis generates random order and cancel sequences.
  After every step it checks that:
  - the book is never crossed;
  - the book holds exactly the orders and quantities that an independent model predicts;
  - every trade respects both orders' limits and executes at the resting price;
  - no shares are created or lost: each order's quantity = filled + resting + cancelled.

  It also checks that the generator and the demo output are identical for the same seed.
- `tests/test_demo.py`: runs `python -m speedbump demo` twice and compares the output.

## Roadmap

1. **Phase 0 (this):** continuous matching engine, generator, demo, tests, CI.
2. A deliberately simple reference engine, to cross-check this one on random order flow.
3. A batch auction engine: collect orders for an interval, then clear at one price.
4. An event-driven simulation with latency, a fair value that jumps, market makers,
   fast and slow traders, and background traders.
5. A paired-seed experiment comparing continuous trading with batch auctions, with
   bootstrap confidence intervals.
6. Throughput and latency benchmarks.

Results from later phases will describe this simulation, not real markets.

## Learning guide

`docs/LEARN.md` follows one order through the code, explains each data structure and
its complexity, and ends with ten interview questions with answers.
