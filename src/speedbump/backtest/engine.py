"""The event loop: replay bars in date order and enforce the timing rules.

Each simulated day runs in this order:
  1. OPEN:  fill the orders the strategy sent yesterday, at today's open +/- slippage.
  2. CLOSE: value the portfolio at today's close.
  3. AFTER CLOSE: show the strategy today's completed bar; queue any order it returns.
So a decision made with day t's close can execute no earlier than day t+1's open, and
an order still queued after the last bar is reported as unexecuted, never filled.
"""

import datetime as dt
from collections.abc import Sequence
from dataclasses import dataclass

from speedbump.backtest.costs import CostModel
from speedbump.backtest.portfolio import Fill, Portfolio, TradeRejected
from speedbump.backtest.strategy import History, OrderRequest, PortfolioSnapshot, Strategy
from speedbump.data.models import Bar
from speedbump.orders import Side


@dataclass(frozen=True, slots=True)
class PendingOrder:
    signal_date: dt.date
    request: OrderRequest


@dataclass(frozen=True, slots=True)
class RejectedOrder:
    signal_date: dt.date
    execution_date: dt.date
    request: OrderRequest
    reason: str


@dataclass(frozen=True, slots=True)
class EquityPoint:
    date: dt.date
    close: str  # kept as the exact decimal text of the close
    cash_cents: int
    shares: int
    equity_cents: int


@dataclass(frozen=True, slots=True)
class EngineRun:
    portfolio: Portfolio
    equity_curve: tuple[EquityPoint, ...]
    fills: tuple[Fill, ...]
    rejected: tuple[RejectedOrder, ...]
    unexecuted: tuple[PendingOrder, ...]
    final_close: str


def run_engine(
    bars: Sequence[Bar],
    strategy: Strategy,
    initial_cash_cents: int,
    costs: CostModel,
    warmup: Sequence[Bar] = (),
) -> EngineRun:
    """Replay `bars`. `warmup` bars, which must all be strictly earlier, are shown to the
    strategy first so its indicators can initialise; any orders it returns during
    warm-up are discarded, and warm-up days are not part of the equity curve."""
    if not bars:
        raise ValueError("cannot backtest on zero bars")
    if warmup and warmup[-1].date >= bars[0].date:
        raise ValueError("warm-up bars must all be earlier than the first evaluation bar")
    portfolio = Portfolio(initial_cash_cents)
    history = History()
    pending: list[PendingOrder] = []
    rejected: list[RejectedOrder] = []
    curve: list[EquityPoint] = []

    flat = PortfolioSnapshot(initial_cash_cents, 0)
    for bar in warmup:
        history._append(bar)
        strategy.on_bar(history, flat)  # indicators learn the past; the order is ignored

    for bar in bars:
        # 1. OPEN: yesterday's decisions meet today's first price.
        for order in pending:
            reason = _execute(order, bar, portfolio, costs)
            if reason is not None:
                rejected.append(RejectedOrder(order.signal_date, bar.date, order.request, reason))
        pending = []

        # 2. CLOSE: mark to market.
        curve.append(EquityPoint(bar.date, str(bar.close), portfolio.cash_cents,
                                 portfolio.shares, portfolio.equity_cents(bar.close)))

        # 3. AFTER CLOSE: the strategy learns about today, and nothing later.
        history._append(bar)
        snapshot = PortfolioSnapshot(portfolio.cash_cents, portfolio.shares)
        request = strategy.on_bar(history, snapshot)
        if request is not None:
            pending.append(PendingOrder(bar.date, request))

    return EngineRun(portfolio, tuple(curve), tuple(portfolio.fills), tuple(rejected),
                     tuple(pending), str(bars[-1].close))


def _execute(order: PendingOrder, bar: Bar, portfolio: Portfolio, costs: CostModel) -> str | None:
    """Fill one order at this bar's open. Returns a rejection reason, or None if filled."""
    side = order.request.side
    price = costs.fill_price_cents(side, bar.open)
    if side is Side.BUY:
        quantity = order.request.quantity or costs.max_affordable_shares(
            portfolio.cash_cents, price)
        if quantity == 0:
            return "insufficient cash for even one share"
    else:
        quantity = order.request.quantity or portfolio.shares
        if quantity == 0:
            return "no shares to sell (long-only: short selling is not allowed)"
    try:
        trade = portfolio.buy if side is Side.BUY else portfolio.sell
        trade(bar.date, quantity, price, costs.fee_cents(quantity * price), bar.open)
    except TradeRejected as err:
        return str(err)
    return None
