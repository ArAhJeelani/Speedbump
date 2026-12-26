"""The event loop: hand-calculated results, timing, look-ahead prevention, determinism."""

import datetime as dt
from decimal import Decimal

import pytest
from backtest_helpers import HAND_BARS, PriceFollower, Scripted, bar
from hypothesis import given, settings
from hypothesis import strategies as st

from speedbump.backtest.costs import CostModel
from speedbump.backtest.engine import EngineRun, run_engine
from speedbump.backtest.results import BacktestResult, max_drawdown, summarize
from speedbump.backtest.strategy import (
    BuyAndHold,
    CashOnly,
    History,
    OrderRequest,
    PortfolioSnapshot,
    RandomTrader,
    Strategy,
)
from speedbump.data.models import Bar
from speedbump.data.synthetic import generate_synthetic
from speedbump.orders import Side

CAPITAL = 1_000_000  # $10,000.00
COSTS = CostModel(fee_fixed_cents=100, slippage_bps=Decimal(10))  # $1 per trade, 0.10%


def result_of(
    strategy: Strategy, bars: tuple[Bar, ...] = HAND_BARS, costs: CostModel = COSTS
) -> tuple[EngineRun, BacktestResult]:
    run = run_engine(bars, strategy, CAPITAL, costs)
    return run, summarize(run, "s", {}, "HAND", "checksum", False, "all", costs)


# ---- hand-calculated expectations ----------------------------------------------------
# Every number below was worked out on paper from HAND_BARS; see docs/BACKTESTING.md.


def test_buy_and_hold_matches_hand_calculation() -> None:
    run, r = result_of(BuyAndHold())
    # Signal at day 1's close; fill at day 2's open: 50.00 * 1.001 = 50.05.
    # Shares: floor((1,000,000 - 100) / 5,005) = 199. Cost 199 * 5,005 + 100 = 996,095.
    (fill,) = run.fills
    assert (fill.date, fill.quantity, fill.price_cents, fill.fee_cents) == (
        dt.date(2024, 1, 3), 199, 5005, 100)
    assert fill.cash_after_cents == 3_905
    # Equity = 3,905 + 199 * close.
    assert [e.equity_cents for e in run.equity_curve] == [
        1_000_000, 1_038_705, 1_078_505, 1_058_605, 1_138_205]
    assert r.final_equity_cents == 1_138_205
    assert r.net_return == Decimal("0.13820500")
    assert r.total_fees_cents == 100
    assert r.total_slippage_cents == Decimal(995)  # 199 shares * 5 cents
    assert r.gross_return == Decimal("0.13930000")  # (1,138,205 + 100 + 995) / 1e6 - 1
    assert r.unrealized_pnl_cents == 1_134_300 - 996_095
    assert r.realized_pnl_cents == 0
    # Peak 1,078,505 (day 3) to trough 1,058,605 (day 4): a 19,900 cent fall.
    assert r.max_drawdown == (Decimal(19_900) / Decimal(1_078_505)).quantize(Decimal("1e-8"))


def test_round_trip_matches_hand_calculation() -> None:
    plan = {0: OrderRequest(Side.BUY, 100), 2: OrderRequest(Side.SELL),
            4: OrderRequest(Side.BUY, 10)}
    run, r = result_of(Scripted(plan))
    buy, sell = run.fills
    # Buy 100 at day 2 open 50.00 * 1.001 = 50.05: cost 500,500 + 100 fee.
    assert (buy.date, buy.price_cents, buy.cash_after_cents) == (dt.date(2024, 1, 3), 5005, 499_400)
    # Sell at day 4 open 55.00 * 0.999 = 54.945 -> 54.94: proceeds 549,400 - 100.
    assert (sell.date, sell.price_cents) == (dt.date(2024, 1, 5), 5494)
    assert sell.realized_pnl_cents == 549_300 - 500_600 == 48_700
    assert [e.equity_cents for e in run.equity_curve] == [
        1_000_000, 1_019_400, 1_039_400, 1_048_700, 1_048_700]
    assert r.net_return == Decimal("0.04870000")
    assert r.total_slippage_cents == Decimal(500 + 600)
    # With the $2 of fees and $11 of slippage added back, the gross gain is exactly the
    # $5.00 price move on 100 shares: 5%.
    assert r.gross_return == Decimal("0.05000000")
    # The buy signalled on the last day has no next open: reported, never filled.
    (pending,) = r.unexecuted
    assert pending.signal_date == dt.date(2024, 1, 8) and pending.request.quantity == 10


def test_cash_strategy_keeps_equity_constant() -> None:
    run, r = result_of(CashOnly())
    assert {e.equity_cents for e in run.equity_curve} == {CAPITAL}
    assert (r.net_return, r.gross_return, r.max_drawdown) == (Decimal(0),) * 3
    assert r.fills == () and r.total_fees_cents == 0


def test_impossible_orders_are_rejected_and_reported() -> None:
    plan = {0: OrderRequest(Side.SELL), 1: OrderRequest(Side.BUY, 1_000)}
    run, r = result_of(Scripted(plan))
    assert run.fills == ()
    assert [o.reason for o in r.rejected] == [
        "no shares to sell (long-only: short selling is not allowed)",
        # Day 3 open 52.00 * 1.001 = 52.052, rounded up for a buyer to 52.06:
        # 1,000 * 5,206 + 100 fee = 5,206,100 cents.
        "insufficient cash: need 5206100 cents, have 1000000",
    ]
    assert r.rejected[1].execution_date == dt.date(2024, 1, 4)


def test_max_buy_with_too_little_cash_is_rejected() -> None:
    run = run_engine(HAND_BARS, BuyAndHold(), 4_000, COSTS)
    assert run.fills == ()
    assert run.portfolio.cash_cents == 4_000


# ---- timing and look-ahead --------------------------------------------------------------


def test_signals_fill_at_the_next_open_never_the_same_day() -> None:
    plan = {i: OrderRequest(Side.BUY, 1) for i in range(len(HAND_BARS))}
    run, _ = result_of(Scripted(plan), costs=CostModel())
    assert [f.date for f in run.fills] == [b.date for b in HAND_BARS[1:]]
    assert [f.reference_price for f in run.fills] == [b.open for b in HAND_BARS[1:]]


def test_strategy_sees_exactly_the_bars_up_to_today() -> None:
    strategy = Scripted({})
    run_engine(HAND_BARS, strategy, CAPITAL, COSTS)
    assert strategy.seen_lengths == [1, 2, 3, 4, 5]


def test_future_bars_are_not_reachable_from_history() -> None:
    class Peeker:
        name = "peeker"
        warmup_bars = 0

        def parameters(self) -> dict[str, object]:
            return {}

        def on_bar(self, history: History, portfolio: PortfolioSnapshot) -> None:
            with pytest.raises(IndexError):
                history[len(history)]  # tomorrow does not exist yet
            assert list(history) == list(HAND_BARS[: len(history)])

    run_engine(HAND_BARS, Peeker(), CAPITAL, COSTS)  # type: ignore[arg-type]


@settings(max_examples=60, deadline=None)
@given(st.integers(0, 10_000), st.integers(0, 10_000), st.integers(2, 120))
def test_changing_future_prices_never_changes_earlier_decisions(
    seed: int, other_seed: int, cut: int
) -> None:
    original = generate_synthetic(seed=seed, days=150).bars
    replacement = generate_synthetic(seed=other_seed, days=150, start_price=Decimal(37)).bars
    # Same dates; every bar after `cut` replaced with unrelated prices.
    altered = original[:cut] + tuple(
        Bar(o.date, r.open, r.high, r.low, r.close, r.volume)
        for o, r in zip(original[cut:], replacement[cut:], strict=True)
    )
    a, b = PriceFollower(), PriceFollower()
    run_a = run_engine(original, a, CAPITAL, COSTS)
    run_b = run_engine(altered, b, CAPITAL, COSTS)

    assert a.decisions[:cut] == b.decisions[:cut]
    last_known = original[cut - 1].date
    assert [f for f in run_a.fills if f.date <= last_known] == [
        f for f in run_b.fills if f.date <= last_known]
    assert run_a.equity_curve[:cut] == run_b.equity_curve[:cut]


# ---- determinism ------------------------------------------------------------------------


def test_same_inputs_give_identical_runs() -> None:
    bars = generate_synthetic(seed=5, days=300).bars
    first = run_engine(bars, RandomTrader(seed=9, trade_probability=0.2), CAPITAL, COSTS)
    second = run_engine(bars, RandomTrader(seed=9, trade_probability=0.2), CAPITAL, COSTS)
    assert first.fills == second.fills and first.equity_curve == second.equity_curve
    assert len(first.fills) > 10
    third = run_engine(bars, RandomTrader(seed=10, trade_probability=0.2), CAPITAL, COSTS)
    assert third.fills != first.fills


def test_empty_input_is_an_error() -> None:
    with pytest.raises(ValueError):
        run_engine((), CashOnly(), CAPITAL, COSTS)


def test_max_drawdown_by_hand() -> None:
    from speedbump.backtest.engine import EquityPoint

    def curve(*values: int) -> tuple[EquityPoint, ...]:
        return tuple(EquityPoint(dt.date(2024, 1, 1) + dt.timedelta(days=i), "1", 0, 0, v)
                     for i, v in enumerate(values))

    assert max_drawdown(curve(100, 120, 90, 130, 117)) == Decimal(30) / 120  # 25%
    assert max_drawdown(curve(100, 110, 120)) == 0


def test_sub_cent_adjusted_prices_are_handled() -> None:
    bars = (bar("2024-01-02", "27.3456", "27.5", "27.1", "27.2001"),
            bar("2024-01-03", "27.3456", "27.5", "27.1", "27.4449"))
    run, r = result_of(BuyAndHold(), bars, CostModel())
    (fill,) = run.fills
    assert fill.price_cents == 2735  # rounded up against the buyer
    # 365 shares * 27.4449 = 10017.3885 -> valued at 1,001,739 cents (half-even).
    assert fill.quantity == 1_000_000 // 2735 == 365
    assert r.final_equity_cents == run.portfolio.cash_cents + 1_001_739
