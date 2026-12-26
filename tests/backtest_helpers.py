"""Fixtures for backtest tests. The bars are hand-made test data, not market data."""

import datetime as dt
from decimal import Decimal

from speedbump.backtest.strategy import History, OrderRequest, ParamValue, PortfolioSnapshot
from speedbump.data.models import Bar
from speedbump.orders import Side


def bar(date: str, o: str, h: str, low: str, c: str, v: int = 1000) -> Bar:
    return Bar(dt.date.fromisoformat(date), Decimal(o), Decimal(h), Decimal(low), Decimal(c),
               Decimal(v))


# Five trading days, used for the hand-calculated expectations in test_backtest_engine.py.
HAND_BARS = (
    bar("2024-01-02", "50", "51", "49", "50"),
    bar("2024-01-03", "50", "53", "50", "52"),
    bar("2024-01-04", "52", "55", "51", "54"),
    bar("2024-01-05", "55", "56", "53", "53"),
    bar("2024-01-08", "53", "58", "52", "57"),
)


class Scripted:
    """Sends a fixed order on given days (index into the replay, 0-based)."""

    name = "scripted"
    warmup_bars = 0

    def __init__(self, plan: dict[int, OrderRequest]) -> None:
        self.plan = plan
        self.seen_lengths: list[int] = []

    def parameters(self) -> dict[str, ParamValue]:
        return {}

    def on_bar(self, history: History, portfolio: PortfolioSnapshot) -> OrderRequest | None:
        self.seen_lengths.append(len(history))
        return self.plan.get(len(history) - 1)


class PriceFollower:
    """Buy after an up-close, sell after a down-close. It reads prices, which makes it a
    meaningful subject for look-ahead tests (unlike the random strategy)."""

    name = "price-follower"
    warmup_bars = 0

    def __init__(self) -> None:
        self.decisions: list[tuple[dt.date, Side | None]] = []

    def parameters(self) -> dict[str, ParamValue]:
        return {}

    def on_bar(self, history: History, portfolio: PortfolioSnapshot) -> OrderRequest | None:
        decision: Side | None = None
        if len(history) >= 2:
            today, yesterday = history[-1].close, history[-2].close
            if today > yesterday and portfolio.shares == 0:
                decision = Side.BUY
            elif today < yesterday and portfolio.shares > 0:
                decision = Side.SELL
        self.decisions.append((history.latest.date, decision))
        return None if decision is None else OrderRequest(decision)
