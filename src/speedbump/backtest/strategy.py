"""The strategy interface and the three baseline strategies.

A strategy is called once per day, after that day's bar is complete, and may return one
order request. The engine executes it at the *next* day's open. A strategy only ever
receives a History holding bars up to today: the engine appends one bar per day, so
future bars do not exist anywhere the strategy can reach.
"""

import random
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Protocol

from speedbump.data.models import Bar
from speedbump.orders import Side

ParamValue = str | int | float | None


@dataclass(frozen=True, slots=True)
class OrderRequest:
    """What a strategy wants to do at the next open.

    quantity=None means "as many as possible": a buy uses all available cash at the
    fill price, a sell closes the whole position. The strategy cannot know tomorrow's
    open, so it cannot compute an exact affordable quantity itself.
    """

    side: Side
    quantity: int | None = None

    def __post_init__(self) -> None:
        if self.quantity is not None and (type(self.quantity) is not int or self.quantity <= 0):
            raise ValueError("quantity must be a positive int or None")


@dataclass(frozen=True, slots=True)
class PortfolioSnapshot:
    """A read-only copy of the portfolio, so a strategy cannot change the accounting."""

    cash_cents: int
    shares: int


class History:
    """The bars a strategy may see: everything up to and including the current day."""

    def __init__(self) -> None:
        self._bars: list[Bar] = []

    def _append(self, bar: Bar) -> None:  # engine only
        self._bars.append(bar)

    def __len__(self) -> int:
        return len(self._bars)

    def __getitem__(self, index: int) -> Bar:
        return self._bars[index]  # history[-1] is today; history[-2] is yesterday

    def __iter__(self) -> Iterator[Bar]:
        return iter(self._bars)

    @property
    def latest(self) -> Bar:
        return self._bars[-1]


class Strategy(Protocol):
    name: str

    def parameters(self) -> dict[str, ParamValue]:
        """Everything needed to reproduce this strategy, recorded in the results."""
        ...

    def on_bar(self, history: History, portfolio: PortfolioSnapshot) -> OrderRequest | None:
        ...


class BuyAndHold:
    """Invest everything at the first opportunity and never sell: the passive benchmark."""

    name = "buy-and-hold"

    def parameters(self) -> dict[str, ParamValue]:
        return {}

    def on_bar(self, history: History, portfolio: PortfolioSnapshot) -> OrderRequest | None:
        if len(history) == 1:  # first day: buy at the first open we are allowed to use
            return OrderRequest(Side.BUY)
        return None


class CashOnly:
    """Never trade. Any equity change would reveal an accounting bug."""

    name = "cash"

    def parameters(self) -> dict[str, ParamValue]:
        return {}

    def on_bar(self, history: History, portfolio: PortfolioSnapshot) -> OrderRequest | None:
        return None


class RandomTrader:
    """Each day, with probability trade_probability, flip between all-in and all-out.

    A strategy with no information. Any real strategy should beat it after costs; one
    that cannot is indistinguishable from luck.
    """

    name = "random"

    def __init__(self, seed: int, trade_probability: float = 0.05) -> None:
        if not 0 <= trade_probability <= 1:
            raise ValueError("trade_probability must be between 0 and 1")
        self.seed = seed
        self.trade_probability = trade_probability
        self._rng = random.Random(seed)  # private generator: same seed, same trades

    def parameters(self) -> dict[str, ParamValue]:
        return {"seed": self.seed, "trade_probability": self.trade_probability}

    def on_bar(self, history: History, portfolio: PortfolioSnapshot) -> OrderRequest | None:
        # Draw every day, trade or not, so the random sequence does not depend on
        # earlier fills: the same seed gives the same decision dates on any data.
        if self._rng.random() >= self.trade_probability:
            return None
        return OrderRequest(Side.SELL if portfolio.shares > 0 else Side.BUY)


STRATEGIES = ("buy-and-hold", "cash", "random")


def make_strategy(name: str, seed: int | None = None,
                  trade_probability: float = 0.05) -> Strategy:
    if name == "buy-and-hold":
        return BuyAndHold()
    if name == "cash":
        return CashOnly()
    if name == "random":
        if seed is None:
            raise ValueError("the random strategy needs an explicit --seed")
        return RandomTrader(seed, trade_probability)
    raise ValueError(f"unknown strategy {name!r}; choose from {', '.join(STRATEGIES)}")
