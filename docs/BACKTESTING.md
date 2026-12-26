# Learning the SpeedBump backtester (about 30 minutes)

For a first-year CS student. Read it with `src/speedbump/backtest/` open beside it.

## 1. What a backtest is

A backtest asks: *if I had followed this rule in the past, what would have happened to
my money?* You replay historical prices one day at a time, let a strategy decide what to
do, simulate the trades it asks for, including costs, and track the portfolio's value.

It's easy to build a backtest that lies. The classic ways are:
- letting the strategy see the future (look-ahead);
- ignoring costs;
- tuning on the same data you report.

Most of the design below exists to prevent those three.

## 2. Architecture

```
saved dataset ──► runner.select_bars()  (train / validation; test is LOCKED)
                        │
                        ▼
                 engine.run_engine()  ── the day loop ──┐
                   │        ▲                           │
       on_bar(history,      │ OrderRequest              │ fills at next open
       snapshot)            │                           ▼
                 ┌──────────┴──────┐            ┌──────────────┐
                 │    Strategy     │            │  Portfolio   │◄── CostModel
                 │ (buy-and-hold,  │            │ cash, shares,│    (slippage,
                 │  cash, random)  │            │ basis, P&L   │     fees)
                 └─────────────────┘            └──────────────┘
                                                        │
                 results.summarize() ◄── equity curve, fills, rejections
                        │
                        ▼
          JSON summary + equity CSV + trades CSV  (byte-identical on rerun)
```

| File | Responsibility |
|---|---|
| `costs.py` | `CostModel`: fill price after slippage, fee per trade, max affordable shares |
| `portfolio.py` | `Portfolio`: cash, shares, cost basis, realized P&L, fees, trade history |
| `strategy.py` | The `Strategy` interface, `History`, `OrderRequest`, the 3 baseline strategies |
| `engine.py` | The day loop and its timing rules |
| `results.py` | Metrics (returns, drawdown) and the JSON/CSV export |
| `runner.py` | Picks a partition, locks the test set, runs everything |
| `cli.py` | `speedbump backtest ...` |

Each file has one job, so each can be tested on its own. The portfolio knows nothing
about strategies, and the strategy knows nothing about cash accounting.

## 3. The lifecycle of a trading signal

Every simulated day has three steps, always in this order (`engine.py`):

1. **Open.** Fill the orders the strategy sent *yesterday*, at today's open, adjusted
   for slippage, plus fees.
2. **Close.** Value the portfolio at today's close and record a point on the equity
   curve.
3. **After the close.** Append today's bar to `History` and call
   `strategy.on_bar(history, snapshot)`. If it returns an `OrderRequest`, queue it for
   tomorrow.

So a signal is born after day *t*'s close, waits overnight, and becomes a trade at day
*t+1*'s open. Then:
- If the cash or shares aren't there, the order is **rejected**, with a reason kept in
  the results.
- If the strategy signals on the very last day, there is no tomorrow, so the order is
  reported as **unexecuted**. It is never silently filled at a made-up price.

`OrderRequest(side, quantity=None)` means "as much as possible". The strategy can't
know tomorrow's open, so it can't compute how many shares it can afford. The engine
works that out at fill time.

## 4. Look-ahead bias, and how the code blocks it

Look-ahead bias means a decision uses information that would not have existed yet.
Examples:
- deciding with today's close, then trading at today's open, which happened hours
  earlier;
- an indicator whose window includes tomorrow.

The defences:
- **The data isn't there.** `History` starts empty, and the engine appends one bar per
  day. When the strategy runs on day *t*, bars *t+1* onward exist only inside the
  engine, which the strategy has no reference to. `history[len(history)]` raises
  `IndexError`. (Python has no truly private fields: a determined strategy could call
  `history._append`, but that only corrupts its own view, never the engine's prices.)
- **Timing is fixed by the loop.** Fills happen in step 1, before the strategy ever sees
  that day.
- **A test proves it.** `test_changing_future_prices_never_changes_earlier_decisions`
  runs a price-reading strategy twice. The second run uses data where every bar after
  day *k* is replaced with unrelated prices. Every decision, fill and equity value up
  to day *k* must be identical. Hypothesis tries this for many seeds and values of *k*.
- **The test set is locked.** `runner.select_bars` refuses `test` and `all` unless you
  pass `--use-test-set`. Develop on train, tune on validation, and touch test once.

## 5. How a trade changes the portfolio

All money is **integer cents**, the same convention as the Phase 0 exchange, so adding
and subtracting money is exact.

| Field | Buy *q* shares at price *p*, fee *f* | Sell *q* of *N* shares |
|---|---|---|
| `cash` | − (q·p + f) | + (q·p − f) |
| `shares` | + q | − q |
| `cost_basis` (what the held shares cost, fees included) | + (q·p + f) | − basis·q/N (all of it when selling out) |
| `realized_pnl` | unchanged | + (q·p − f − removed basis) |

Market value = shares × close, rounded to the nearest cent for valuation only.
Unrealized P&L = market value − cost basis. Average cost = cost basis ÷ shares.

**The identity that ties it together.** After any sequence of trades:

```
equity = cash + market value = initial cash + realized P&L + unrealized P&L
```

A Hypothesis test checks this after every step of hundreds of random trade sequences.
It also checks that:
- cash and shares never go negative;
- a rejected trade changes nothing;
- final cash = initial + Σ sales − Σ purchases − fees, so no money is created.

**Rounding rules** (`costs.py`):
- Buy prices round **up** to the next cent, and sell prices round **down**.
- The percentage part of a fee rounds **up**.

Rounding therefore never makes a strategy look better than reality.

## 6. Why execution costs matter

Two costs are modelled:
- **Fees:** a fixed amount per trade (`--fee`) plus basis points of the trade value
  (`--fee-bps`). One basis point is 0.01%.
- **Slippage:** you rarely trade at exactly the quoted price. Buyers pay a little more
  and sellers get a little less (`--slippage-bps`, applied to the open).

Costs are paid **on every trade**, so they punish frequent trading. The README
quick-start runs both strategies on the synthetic validation split, at $1 + 1 bp fees
and 5 bps slippage:
- the random strategy made 11 trades and lost 0.82 percentage points to costs (gross
  −8.19% vs net −9.01%);
- buy-and-hold made 1 trade and lost 0.07 points (−7.90% vs −7.97%).

These are synthetic numbers that only illustrate the mechanics, but the lesson is
general: a strategy that looks good before costs can lose money after them. That's why
the results always report both gross and net returns. Gross return adds the costs back,
which is approximate, because without costs the share counts would differ slightly.

## 7. Historical backtesting vs the exchange simulator

| | Phase 0 exchange (`book.py`) | Backtester |
|---|---|---|
| Input | Individual orders | Daily bars: open, high, low, close, volume |
| Price formation | Orders match in a limit order book | Prices are given; we are a *price taker* |
| Fill model | Exact: price-time priority | Modelled: next open ± slippage |
| Question | How does market structure work? | How would a strategy have performed? |

A daily bar is a summary. It doesn't say which orders existed, in what sequence, or at
what sizes, so you can't rebuild the order book from it. The two systems stay separate,
and share only conventions: integer cents and the `Side` enum.

## 8. Data structures and complexity

n = number of bars, F = number of fills.

| Structure | Where | Why |
|---|---|---|
| `tuple[Bar, ...]` | input bars | Immutable: the data can't change mid-backtest |
| `list[Bar]` inside `History` | strategy view | `append` is O(1), and indexing `history[-1]` is O(1) |
| `list[PendingOrder]` | engine | FIFO queue of tomorrow's orders. It holds at most one order per day here |
| `@dataclass(frozen=True)` | `Fill`, `EquityPoint`, `OrderRequest`, `PortfolioSnapshot` | Records that can't be edited after creation. The snapshot stops a strategy changing the books |
| `Protocol` | `Strategy` | Any class with `name`, `parameters()` and `on_bar()` works. No inheritance needed |
| `random.Random(seed)` | `RandomTrader` | A private generator: the same seed gives the same trades |

| Operation | Cost |
|---|---|
| Whole backtest | O(n + F): constant work per day, plus each fill |
| `max_affordable_shares` | O(1): a formula plus at most a couple of correction steps, not a countdown |
| Max drawdown | O(n): one pass tracking the running peak |
| Export | O(n + F) |

Measured with `python scripts/bench_backtest.py` on a Windows ARM laptop (Snapdragon,
Python 3.13): about 270k–350k bars per second, depending on size and strategy, so 40
years of daily data replays in about 35 ms. Profiling (`--profile`) shows no single
hotspot: about a third of the time is the loop itself and a quarter is valuing the
portfolio with `Decimal`. So nothing was optimized.

## 9. Worked example: one complete trade

The data is the hand-made `HAND_BARS` in `tests/backtest_helpers.py`. Starting capital
is $10,000.00 (1,000,000 cents), the fee is $1.00 per trade, slippage is 10 bps, and
the strategy buys 100 shares on day 1, then sells everything on day 3.

| Day | Date | Open | Close |
|---|---|---|---|
| 1 | Jan 2 | 50 | 50 |
| 2 | Jan 3 | 50 | 52 |
| 3 | Jan 4 | 52 | 54 |
| 4 | Jan 5 | 55 | 53 |
| 5 | Jan 8 | 53 | 57 |

1. **Day 1, after the close.** The strategy sees one bar and returns
   `OrderRequest(BUY, 100)`, which is queued. Equity at the close: 1,000,000.
2. **Day 2, at the open.**
   - Fill price: 50.00 × 1.001 = 50.05, so 5,005 cents (already a whole cent).
   - Cost: 100 × 5,005 + 100 fee = 500,600, so cash = 499,400.
   - Cost basis = 500,600, and the average cost is 5,006 cents per share.
   - Slippage cost: 100 × 5 cents = 500.
3. **Day 2, at the close (52).** Equity = 499,400 + 100 × 5,200 = 1,019,400.
   Unrealized P&L = 520,000 − 500,600 = 19,400. Check: 1,000,000 + 0 + 19,400 ✓.
4. **Day 3, at the close (54).** Equity = 1,039,400. After the close the strategy
   returns `OrderRequest(SELL)`, meaning all shares.
5. **Day 4, at the open (55).**
   - Fill price: 55.00 × 0.999 = 54.945, rounded **down** for a seller to 54.94.
   - Proceeds: 100 × 5,494 − 100 = 549,300, so cash = 1,048,700.
   - Realized P&L = 549,300 − 500,600 = **48,700**. Selling everything removes all of
     the basis.
6. **Day 5.** The portfolio is flat; equity stays 1,048,700.
7. **Results.**
   - Net return = 48,700 / 1,000,000 = **4.87%**.
   - Fees = 200 and slippage = 500 + 600 = 1,100 (5,494 vs 5,500 on the sell).
   - Gross return = (1,048,700 + 200 + 1,100) / 1,000,000 − 1 = **5.00%**, exactly the
     $5 move on 100 shares.

`test_round_trip_matches_hand_calculation` asserts every one of these numbers.

## 10. Ten interview questions

**1. Why execute a signal at the next day's open instead of today's close?**
The signal uses today's close, and you only know the close once the market has closed,
so you can't also trade at it. The next open is the first price you could realistically
get. Filling at the same close would be look-ahead bias, and backtests that do it often
look far better than reality.

**2. How do you prove the strategy can't see the future?**
Structurally, the strategy only gets a `History` that grows by one bar per day, so
future bars aren't reachable. Empirically, a property test replaces all prices after a
random day *k* with unrelated data, and checks that every decision, fill and equity
value up to day *k* is unchanged.

**3. Why store money as integer cents?**
Integer addition is exact. With floats, `0.1 + 0.2 != 0.3`, so cash would drift and
accounting identities would fail by tiny amounts. Where a percentage produces fractions
of a cent, the code rounds explicitly, and always against the trader.

**4. What accounting invariant do you test?**
Equity = initial cash + realized P&L + unrealized P&L, exactly, after every trade.
Cost basis includes buy fees, so realized P&L is net of all fees. The test also checks
that cash and shares never go negative and that rejected trades change nothing.

**5. How do you compute the maximum number of shares you can afford?**
Solve q·p·(1 + bps) + fixed ≤ cash for q and take the floor. Rounding the fee up only
makes the cost larger, so q + 1 never fits, and at most a couple of steps down fix any
rounding. That's O(1) instead of counting down one share at a time. A property test
checks that cost(q) ≤ cash < cost(q + 1).

**6. What's the difference between realized and unrealized P&L?**
Realized P&L is locked in by selling: proceeds minus the cost basis of the shares sold.
Unrealized P&L is the paper gain on shares still held: market value minus their cost
basis. Selling converts unrealized into realized.

**7. Why include a cash-only strategy and a random strategy?**
They are controls. Cash-only must end exactly where it started; any change reveals an
accounting bug. Random trading shows what pure luck plus costs looks like, so a real
strategy has to beat it convincingly to mean anything. Buy-and-hold is the passive
benchmark most active strategies fail to beat.

**8. What's maximum drawdown and how is it computed?**
It's the largest percentage fall from a running peak of equity to a later trough, a
measure of pain and risk that returns alone hide. Make one pass, keep the highest
equity so far, and track the largest (peak − equity) / peak. That's O(n).

**9. Why can't you rebuild an order book from daily bars?**
A bar is four prices and a volume, a summary of thousands of orders. The individual
orders, their timing and their sizes are gone, so the backtester models fills (next
open ± slippage) instead of matching orders. The exchange simulator and the backtester
answer different questions and stay separate.

**10. How do you keep results reproducible?**
- Every input is pinned: the dataset checksum, the strategy parameters including the
  seed, and the cost model are all written into the result JSON.
- The outputs have no timestamps, and money is written as decimal strings.
- The random strategy uses a private seeded generator that draws once per day whether
  or not it trades.

Running the same command twice produces byte-identical files, and a test checks that.
