"""Build any strategy from its name and parameters (used by the CLI and experiments)."""

from collections.abc import Callable
from typing import Any

from speedbump.backtest.signals import Breakout, MeanReversion, Momentum, TrendFollowing
from speedbump.backtest.strategy import BuyAndHold, CashOnly, RandomTrader, Strategy

FACTORIES: dict[str, Callable[..., Strategy]] = {
    "buy-and-hold": BuyAndHold,
    "cash": CashOnly,
    "random": RandomTrader,
    "trend": TrendFollowing,
    "mean-reversion": MeanReversion,
    "momentum": Momentum,
    "breakout": Breakout,
}
STRATEGIES = tuple(FACTORIES)


def make_strategy(name: str, **params: Any) -> Strategy:
    factory = FACTORIES.get(name)
    if factory is None:
        raise ValueError(f"unknown strategy {name!r}; choose from {', '.join(STRATEGIES)}")
    if name == "random" and params.get("seed") is None:
        raise ValueError("the random strategy needs an explicit --seed")
    params = {k: v for k, v in params.items() if v is not None}
    try:
        return factory(**params)
    except TypeError as err:  # an unknown parameter name
        raise ValueError(f"bad parameters for {name}: {err}") from None
