"""The four research strategies: trend following, mean reversion, momentum, breakout.

All are single-asset and long-only: each decides, after every close, whether it *wants*
to be long or flat, and the shared helper turns that into an order only when the wish
differs from the current position. Deciding a target state (instead of reacting to a
one-day crossover event) means a strategy that starts mid-trend still takes the
position, and a rejected order is simply retried the next day.

Each strategy updates its own incremental indicators once per bar, using only
history.latest: today's bar, which is already complete when on_bar is called.
"""

from decimal import Decimal

from speedbump.backtest.indicators import EMA, SMA, RollingMax, RollingMin, RollingReturn, ZScore
from speedbump.backtest.strategy import History, OrderRequest, ParamValue, PortfolioSnapshot
from speedbump.orders import Side


def order_toward(want_long: bool | None, portfolio: PortfolioSnapshot) -> OrderRequest | None:
    """None means "no opinion yet" (indicators warming up): keep whatever we hold."""
    if want_long is None:
        return None
    if want_long and portfolio.shares == 0:
        return OrderRequest(Side.BUY)
    if not want_long and portfolio.shares > 0:
        return OrderRequest(Side.SELL)
    return None


def _decimal(value: object, name: str) -> Decimal:
    # str() first so a JSON float like 0.1 becomes Decimal("0.1"), not 0.1000000000000000055.
    try:
        result = Decimal(str(value))
    except ArithmeticError:
        raise ValueError(f"{name} must be a number, got {value!r}") from None
    if not result.is_finite():
        raise ValueError(f"{name} must be finite, got {value!r}")
    return result


class TrendFollowing:
    """Moving-average crossover. Hypothesis: prices trend, so be long while the short
    average is above the long one (recent prices higher than older ones)."""

    name = "trend"

    def __init__(self, short_window: int = 50, long_window: int = 200,
                 average: str = "sma") -> None:
        if not (isinstance(short_window, int) and isinstance(long_window, int)
                and 1 <= short_window < long_window):
            raise ValueError("need integer windows with 1 <= short_window < long_window")
        if average not in ("sma", "ema"):
            raise ValueError("average must be 'sma' or 'ema'")
        self.short_window, self.long_window, self.average = short_window, long_window, average
        kind = SMA if average == "sma" else EMA
        self._short, self._long = kind(short_window), kind(long_window)
        self.warmup_bars = long_window - 1  # with today's bar, the long average is ready

    def parameters(self) -> dict[str, ParamValue]:
        return {"short_window": self.short_window, "long_window": self.long_window,
                "average": self.average}

    def on_bar(self, history: History, portfolio: PortfolioSnapshot) -> OrderRequest | None:
        close = history.latest.close
        short, long = self._short.update(close), self._long.update(close)
        want = None if short is None or long is None else short > long
        return order_toward(want, portfolio)


class MeanReversion:
    """Z-score reversion. Hypothesis: unusually large drops are partly temporary, so buy
    when the close is entry_z standard deviations below its rolling mean and exit once
    it has recovered to exit_z."""

    name = "mean-reversion"

    def __init__(self, window: int = 20, entry_z: object = "-2", exit_z: object = "0") -> None:
        self.window = window
        self.entry_z, self.exit_z = _decimal(entry_z, "entry_z"), _decimal(exit_z, "exit_z")
        if self.entry_z >= self.exit_z:
            raise ValueError("entry_z must be below exit_z (buy low, sell higher)")
        self._z = ZScore(window)  # validates window >= 2
        self.warmup_bars = window - 1

    def parameters(self) -> dict[str, ParamValue]:
        return {"window": self.window, "entry_z": str(self.entry_z), "exit_z": str(self.exit_z)}

    def on_bar(self, history: History, portfolio: PortfolioSnapshot) -> OrderRequest | None:
        z = self._z.update(history.latest.close)
        if z is None:  # warming up, or zero variance: no defined signal
            return None
        want = z <= self.entry_z if portfolio.shares == 0 else z < self.exit_z
        return order_toward(want, portfolio)


class Momentum:
    """Time-series momentum. Hypothesis: assets that rose over the past months tend to
    keep rising, so be long while the trailing return exceeds the threshold."""

    name = "momentum"

    def __init__(self, lookback: int = 126, threshold: object = "0") -> None:
        self.lookback = lookback
        self.threshold = _decimal(threshold, "threshold")
        self._return = RollingReturn(lookback)
        self.warmup_bars = lookback

    def parameters(self) -> dict[str, ParamValue]:
        return {"lookback": self.lookback, "threshold": str(self.threshold)}

    def on_bar(self, history: History, portfolio: PortfolioSnapshot) -> OrderRequest | None:
        ret = self._return.update(history.latest.close)
        return order_toward(None if ret is None else ret > self.threshold, portfolio)


class Breakout:
    """Donchian channel breakout. Hypothesis: a close above the highest high of the
    previous entry_window days starts a new move; exit on a close below the lowest low
    of the previous exit_window days.

    The channels must exclude today: today's close can never exceed a maximum that
    already includes today's high. So the channel is read *before* today's bar is added.
    """

    name = "breakout"

    def __init__(self, entry_window: int = 55, exit_window: int = 20) -> None:
        self.entry_window, self.exit_window = entry_window, exit_window
        self._highs, self._lows = RollingMax(entry_window), RollingMin(exit_window)
        self.warmup_bars = max(entry_window, exit_window)

    def parameters(self) -> dict[str, ParamValue]:
        return {"entry_window": self.entry_window, "exit_window": self.exit_window}

    def on_bar(self, history: History, portfolio: PortfolioSnapshot) -> OrderRequest | None:
        bar = history.latest
        prior_high, prior_low = self._highs.value, self._lows.value  # previous days only
        self._highs.update(bar.high)
        self._lows.update(bar.low)
        if prior_high is None or prior_low is None:
            return None
        want = bar.close > prior_high if portfolio.shares == 0 else bar.close >= prior_low
        return order_toward(want, portfolio)
