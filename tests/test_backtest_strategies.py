"""The four research strategies: entry/exit signals on hand-built price series, warm-up,
look-ahead prevention, determinism, cost sensitivity, and the new result metrics.

All price series here are hand-made test data, not market data.
"""

import datetime as dt
from decimal import Decimal

import pytest
from backtest_helpers import Scripted
from hypothesis import given, settings
from hypothesis import strategies as st

from speedbump.backtest.costs import CostModel
from speedbump.backtest.engine import EquityPoint, run_engine
from speedbump.backtest.portfolio import Fill
from speedbump.backtest.registry import make_strategy
from speedbump.backtest.results import exposure, sharpe_ratio, win_rate
from speedbump.backtest.runner import run_backtest, select_bars, warmup_bars
from speedbump.backtest.signals import Breakout, MeanReversion, Momentum, TrendFollowing
from speedbump.backtest.strategy import History, OrderRequest, PortfolioSnapshot, Strategy
from speedbump.data.models import Bar
from speedbump.data.synthetic import generate_synthetic
from speedbump.orders import Side

CAPITAL = 1_000_000  # $10,000
NO_COSTS = CostModel()
START = dt.date(2024, 1, 1)


def bars_from_closes(closes: list[int], spread: int = 1) -> tuple[Bar, ...]:
    """One bar per close (consecutive calendar days); high/low = close +/- spread."""
    return tuple(
        Bar(START + dt.timedelta(days=i), Decimal(c), Decimal(c + spread),
            Decimal(c - spread), Decimal(c), Decimal(1000))
        for i, c in enumerate(closes)
    )


def signals(strategy: Strategy, bars: tuple[Bar, ...]) -> list[tuple[int, Side]]:
    """Feed bars one by one, pretending every order fills: (bar index, side) per signal."""
    history, shares, out = History(), 0, []
    for i, bar in enumerate(bars):
        history._append(bar)
        order = strategy.on_bar(history, PortfolioSnapshot(CAPITAL, shares))
        if order is not None:
            out.append((i, order.side))
            shares = 10 if order.side is Side.BUY else 0
    return out


# ---- entry and exit signals --------------------------------------------------------------


def test_trend_following_crossover() -> None:
    # SMA(2) vs SMA(3). Index 4: short (9+10)/2 = 9.5 > long (8+9+10)/3 = 9 -> buy.
    # Index 6: short (11+8)/2 = 9.5 < long (10+11+8)/3 = 9.67 -> sell.
    bars = bars_from_closes([10, 9, 8, 9, 10, 11, 8, 7])
    assert signals(TrendFollowing(2, 3), bars) == [(4, Side.BUY), (6, Side.SELL)]


def test_trend_following_starts_mid_trend() -> None:
    # Already trending up when the averages become ready: it takes the position at once
    # instead of waiting for a crossover that already happened.
    assert signals(TrendFollowing(2, 3), bars_from_closes([1, 2, 3, 4])) == [(2, Side.BUY)]


def test_mean_reversion_entry_and_exit() -> None:
    # window 3. Index 4: [10, 10, 7] mean 9, std sqrt(3) = 1.732, z = -1.15 <= -1 -> buy.
    # Index 5: [10, 7, 10] mean 9, z = +0.58 >= 0 -> sell.
    bars = bars_from_closes([10, 10, 10, 10, 7, 10])
    assert signals(MeanReversion(3, -1, 0), bars) == [(4, Side.BUY), (5, Side.SELL)]


def test_mean_reversion_holds_until_exit_threshold() -> None:
    # Index 5: [10, 7, 8] mean 8.33, z = -0.22: still below exit 0, so keep holding.
    bars = bars_from_closes([10, 10, 10, 10, 7, 8, 12])
    assert signals(MeanReversion(3, -1, 0), bars) == [(4, Side.BUY), (6, Side.SELL)]


def test_mean_reversion_zero_variance_gives_no_signal() -> None:
    assert signals(MeanReversion(3, -1, 0), bars_from_closes([5] * 10)) == []


def test_mean_reversion_rejects_backwards_thresholds() -> None:
    with pytest.raises(ValueError, match="below exit_z"):
        MeanReversion(20, entry_z=0, exit_z=-1)
    with pytest.raises(ValueError, match="number"):
        MeanReversion(20, entry_z="abc")


def test_momentum_threshold() -> None:
    # lookback 2. Index 3: 106/100 - 1 = 6% > 5% -> buy. Index 4: 110/100 -> hold.
    # Index 5: 104/106 - 1 < 5% -> sell.
    bars = bars_from_closes([100, 100, 100, 106, 110, 104, 100])
    assert signals(Momentum(2, "0.05"), bars) == [(3, Side.BUY), (5, Side.SELL)]


def test_breakout_channel_excludes_today() -> None:
    # entry/exit windows 2, high = close + 1, low = close - 1.
    # Index 3: close 12 > max(high of days 1-2) = 11 -> buy. (Had the channel included
    # today, its high of 13 would make a breakout impossible.)
    # Index 5: close 8 < min(low of days 3-4) = min(11, 10) = 10 -> sell.
    bars = bars_from_closes([10, 10, 10, 12, 11, 8])
    assert signals(Breakout(2, 2), bars) == [(3, Side.BUY), (5, Side.SELL)]


def test_insufficient_observations_give_no_signals() -> None:
    short = bars_from_closes([1, 2, 3, 4, 5])  # rising: every strategy would buy if ready
    assert signals(TrendFollowing(5, 6), short) == []
    assert signals(MeanReversion(6, -1, 0), short) == []
    assert signals(Momentum(5), short) == []
    assert signals(Breakout(5, 2), short) == []


def test_invalid_trend_parameters() -> None:
    for kwargs in ({"short_window": 5, "long_window": 5}, {"short_window": 0},
                   {"average": "wma"}):
        with pytest.raises(ValueError):
            TrendFollowing(**kwargs)  # type: ignore[arg-type]


def test_registry_builds_every_strategy_with_parameters() -> None:
    s = make_strategy("trend", short_window=20, long_window=100, average="ema")
    assert s.parameters() == {"short_window": 20, "long_window": 100, "average": "ema"}
    assert make_strategy("mean-reversion", entry_z=-1.5).parameters()["entry_z"] == "-1.5"
    with pytest.raises(ValueError, match="bad parameters"):
        make_strategy("momentum", window=5)


# ---- warm-up ----------------------------------------------------------------------------


def test_warmup_bars_produce_no_trades_and_no_equity_points() -> None:
    bars = bars_from_closes(list(range(10, 20)))
    warm, evaluate = bars[:5], bars[5:]
    always_buy = Scripted({i: OrderRequest(Side.BUY, 1) for i in range(10)})
    run = run_engine(evaluate, always_buy, CAPITAL, NO_COSTS, warmup=warm)
    assert run.equity_curve[0].date == evaluate[0].date and len(run.equity_curve) == 5
    assert all(f.date >= evaluate[0].date for f in run.fills)
    assert run.fills[0].date == evaluate[1].date  # first eval signal, next open
    # The strategy did see the warm-up bars (history grew from 1, not from 6).
    assert always_buy.seen_lengths == list(range(1, 11))


def test_warmup_lets_a_strategy_trade_on_the_first_evaluation_day() -> None:
    bars = bars_from_closes([1, 2, 3, 4, 5, 6])
    cold = run_engine(bars[2:], TrendFollowing(2, 3), CAPITAL, NO_COSTS)
    warm = run_engine(bars[2:], TrendFollowing(2, 3), CAPITAL, NO_COSTS, warmup=bars[:2])
    # Cold: the long average is ready on eval day 2, fill on day 3. Warm: ready on day 0.
    assert cold.fills[0].date == bars[5].date
    assert warm.fills[0].date == bars[3].date
    assert warm.equity_curve[0].equity_cents == CAPITAL  # warm-up added no returns


def test_warmup_must_be_strictly_earlier() -> None:
    bars = bars_from_closes([1, 2, 3, 4])
    with pytest.raises(ValueError, match="earlier"):
        run_engine(bars[2:], TrendFollowing(2, 3), CAPITAL, NO_COSTS, warmup=bars[:3])


def test_runner_takes_warmup_from_the_bars_just_before_the_partition() -> None:
    ds = generate_synthetic(seed=3, days=1000)
    validation = select_bars(ds, "validation", use_test_set=False)
    warm = warmup_bars(ds, validation[0], 199)
    assert len(warm) == 199 and warm[-1].date < validation[0].date
    assert ds.bars.index(warm[-1]) + 1 == ds.bars.index(validation[0])  # contiguous

    result = run_backtest(ds, TrendFollowing(), CAPITAL, NO_COSTS, "validation")
    assert (result.warmup_used, result.warmup_needed) == (199, 199)
    assert result.equity_curve[0].date == validation[0].date

    # Train starts at the first bar: nothing earlier exists, and that is reported.
    train = run_backtest(ds, TrendFollowing(), CAPITAL, NO_COSTS, "train")
    assert (train.warmup_used, train.warmup_needed) == (0, 199)


# ---- look-ahead, determinism, costs -----------------------------------------------------

SMALL = {
    "trend": {"short_window": 3, "long_window": 8},
    "mean-reversion": {"window": 5, "entry_z": "-1", "exit_z": "0"},
    "momentum": {"lookback": 5},
    "breakout": {"entry_window": 5, "exit_window": 3},
}


@pytest.mark.parametrize("name", list(SMALL))
@settings(max_examples=25, deadline=None)
@given(seed=st.integers(0, 10_000), other=st.integers(0, 10_000), cut=st.integers(10, 140))
def test_future_prices_never_change_earlier_trades(
    name: str, seed: int, other: int, cut: int
) -> None:
    original = generate_synthetic(seed=seed, days=150, volatility_bp=200).bars
    replacement = generate_synthetic(seed=other, days=150, start_price=Decimal(37)).bars
    altered = original[:cut] + tuple(
        Bar(o.date, r.open, r.high, r.low, r.close, r.volume)
        for o, r in zip(original[cut:], replacement[cut:], strict=True)
    )
    warm, eval_a, eval_b = original[:8], original[8:], altered[8:]
    run_a = run_engine(eval_a, make_strategy(name, **SMALL[name]), CAPITAL, NO_COSTS, warm)
    run_b = run_engine(eval_b, make_strategy(name, **SMALL[name]), CAPITAL, NO_COSTS, warm)
    last_known = original[cut - 1].date
    assert [f for f in run_a.fills if f.date <= last_known] == [
        f for f in run_b.fills if f.date <= last_known]
    known = [e for e in run_a.equity_curve if e.date <= last_known]
    assert known == list(run_b.equity_curve[:len(known)])


@pytest.mark.parametrize("name", list(SMALL))
def test_strategies_are_deterministic_and_actually_trade(name: str) -> None:
    bars = generate_synthetic(seed=11, days=400, volatility_bp=200).bars
    first = run_engine(bars, make_strategy(name, **SMALL[name]), CAPITAL, NO_COSTS)
    second = run_engine(bars, make_strategy(name, **SMALL[name]), CAPITAL, NO_COSTS)
    assert first.fills == second.fills and first.equity_curve == second.equity_curve
    assert len(first.fills) >= 2  # otherwise this test would prove nothing


@pytest.mark.parametrize("name", list(SMALL))
def test_costs_change_money_but_not_decisions(name: str) -> None:
    bars = generate_synthetic(seed=12, days=400, volatility_bp=200).bars
    costly = CostModel(fee_fixed_cents=100, fee_bps=Decimal(5), slippage_bps=Decimal(10))
    free = run_engine(bars, make_strategy(name, **SMALL[name]), CAPITAL, NO_COSTS)
    paid = run_engine(bars, make_strategy(name, **SMALL[name]), CAPITAL, costly)
    # Signals depend on prices and on being long or flat, never on cash, so the trade
    # dates and sides are identical; only the amounts and the final equity differ.
    assert [(f.date, f.side) for f in free.fills] == [(f.date, f.side) for f in paid.fills]
    assert paid.portfolio.fees_cents > 0
    final = bars[-1].close
    assert paid.portfolio.equity_cents(final) < free.portfolio.equity_cents(final)


def test_one_share_trades_lose_exactly_the_fixed_fees() -> None:
    bars = bars_from_closes([10, 11, 12, 13, 12, 11, 10, 11, 12])
    plan = {0: OrderRequest(Side.BUY, 1), 3: OrderRequest(Side.SELL, 1),
            5: OrderRequest(Side.BUY, 1)}
    free = run_engine(bars, Scripted(plan), CAPITAL, NO_COSTS)
    paid = run_engine(bars, Scripted(plan), CAPITAL, CostModel(fee_fixed_cents=250))
    close = bars[-1].close
    assert free.portfolio.equity_cents(close) - paid.portfolio.equity_cents(close) == 3 * 250


# ---- metrics ----------------------------------------------------------------------------


def curve(*equity: int, shares: int = 0) -> tuple[EquityPoint, ...]:
    return tuple(EquityPoint(START + dt.timedelta(days=i), "1", e, shares, e)
                 for i, e in enumerate(equity))


def test_sharpe_ratio_by_hand_and_undefined_cases() -> None:
    assert sharpe_ratio(curve(100, 100, 100)) is None  # no variation: undefined
    assert sharpe_ratio(curve(100, 110)) is None  # one return: no sample stdev
    assert sharpe_ratio(curve(100, 110, 99)) == 0  # returns +10%, -10%: mean 0
    # Returns +10%, +10%, 0: mean 1/15, sample stdev sqrt(1/300), ratio 1.1547 per day.
    value = sharpe_ratio(curve(100, 110, 121, 121))
    assert value is not None and abs(value - Decimal("18.3303")) < Decimal("0.0001")


def fill(side: Side, pnl: int) -> Fill:
    return Fill(START, side, 1, 100, Decimal(1), 0, Decimal(0), pnl, 0, 0)


def test_win_rate_counts_only_closed_trades() -> None:
    assert win_rate(()) == (0, None)
    assert win_rate((fill(Side.BUY, 0),)) == (0, None)  # nothing closed: undefined
    fills = (fill(Side.BUY, 0), fill(Side.SELL, 50), fill(Side.BUY, 0), fill(Side.SELL, -10),
             fill(Side.SELL, 0))
    assert win_rate(fills) == (3, Decimal(1) / 3)  # a break-even sale is not a win


def test_exposure_is_share_of_days_holding() -> None:
    days = curve(100, 100, shares=0) + curve(100, 100, 100, shares=5)
    assert exposure(days) == Decimal("0.6")
