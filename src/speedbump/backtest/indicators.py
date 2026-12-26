"""Incremental (streaming) technical indicators.

Each indicator is fed one value per day with update() and answers in O(1) amortized time,
instead of recomputing over the whole window (O(window) per day). Every indicator returns
None until it has enough observations: a value computed from too little data would be
misleading, and strategies treat None as "no opinion".

Arithmetic is Decimal. Running sums in floats slowly accumulate rounding error over
thousands of updates; Decimal sums of prices are exact, so the incremental results match
the simple reference implementations in indicator_reference.py.
"""

from collections import deque
from decimal import Decimal


def _check_window(window: int, minimum: int = 1) -> None:
    if type(window) is not int or window < minimum:
        raise ValueError(f"window must be an int >= {minimum}, got {window!r}")


class SMA:
    """Simple moving average of the last `window` values: running sum / window."""

    def __init__(self, window: int) -> None:
        _check_window(window)
        self.window = window
        self._values: deque[Decimal] = deque()
        self._sum = Decimal(0)

    def update(self, value: Decimal) -> Decimal | None:
        # Add the newest value and subtract the one falling out: O(1) per update.
        self._values.append(value)
        self._sum += value
        if len(self._values) > self.window:
            self._sum -= self._values.popleft()
        return self.value

    @property
    def value(self) -> Decimal | None:
        if len(self._values) < self.window:
            return None
        return self._sum / self.window


class EMA:
    """Exponential moving average with alpha = 2 / (window + 1).

    Seeded with the SMA of the first `window` values (a common convention), then
    ema = alpha * value + (1 - alpha) * previous_ema. Recent values weigh more.
    """

    def __init__(self, window: int) -> None:
        _check_window(window)
        self.window = window
        self.alpha = Decimal(2) / (window + 1)
        self._seed = SMA(window)
        self._ema: Decimal | None = None

    def update(self, value: Decimal) -> Decimal | None:
        if self._ema is None:
            self._ema = self._seed.update(value)
        else:
            self._ema = self.alpha * value + (1 - self.alpha) * self._ema
        return self._ema

    @property
    def value(self) -> Decimal | None:
        return self._ema


class RollingStd:
    """Sample standard deviation (divides by window - 1, like pandas' default) of the
    last `window` values, from running sums of x and x squared."""

    def __init__(self, window: int) -> None:
        _check_window(window, minimum=2)  # one value has no spread
        self.window = window
        self._values: deque[Decimal] = deque()
        self._sum = Decimal(0)
        self._sum_sq = Decimal(0)

    def update(self, value: Decimal) -> Decimal | None:
        self._values.append(value)
        self._sum += value
        self._sum_sq += value * value
        if len(self._values) > self.window:
            old = self._values.popleft()
            self._sum -= old
            self._sum_sq -= old * old
        return self.value

    @property
    def mean(self) -> Decimal | None:
        if len(self._values) < self.window:
            return None
        return self._sum / self.window

    @property
    def value(self) -> Decimal | None:
        if len(self._values) < self.window:
            return None
        n = self.window
        variance = (self._sum_sq - self._sum * self._sum / n) / (n - 1)
        # Exact sums make variance >= 0, but guard anyway: sqrt of a negative raises.
        return max(variance, Decimal(0)).sqrt()


class ZScore:
    """How many standard deviations the latest value is from the rolling mean.

    The window includes the latest value (it is known at the close when the decision is
    made). Returns None while warming up and when the window has zero variance, because
    dividing by a zero standard deviation has no meaningful answer.
    """

    def __init__(self, window: int) -> None:
        self._std = RollingStd(window)
        self.window = window
        self._value: Decimal | None = None

    def update(self, value: Decimal) -> Decimal | None:
        std = self._std.update(value)
        mean = self._std.mean
        self._value = None if std is None or mean is None or std == 0 else (value - mean) / std
        return self._value

    @property
    def value(self) -> Decimal | None:
        return self._value


class RollingReturn:
    """Return over the last `window` periods: value_t / value_(t - window) - 1."""

    def __init__(self, window: int) -> None:
        _check_window(window)
        self.window = window
        self._values: deque[Decimal] = deque(maxlen=window + 1)  # deque drops the oldest

    def update(self, value: Decimal) -> Decimal | None:
        self._values.append(value)
        return self.value

    @property
    def value(self) -> Decimal | None:
        if len(self._values) <= self.window or self._values[0] == 0:
            return None
        return self._values[-1] / self._values[0] - 1


class RollingMax:
    """Maximum of the last `window` values using a monotonic deque.

    The deque keeps (index, value) pairs with values in decreasing order. A new value
    removes every smaller value behind it (they can never be the maximum again while the
    new one is in the window), so each value is added and removed at most once:
    O(1) amortized per update instead of O(window) for max(window).
    """

    def __init__(self, window: int) -> None:
        _check_window(window)
        self.window = window
        self._candidates: deque[tuple[int, Decimal]] = deque()
        self._count = 0

    def _beats(self, new: Decimal, old: Decimal) -> bool:
        return new >= old

    def update(self, value: Decimal) -> Decimal | None:
        while self._candidates and self._beats(value, self._candidates[-1][1]):
            self._candidates.pop()
        self._candidates.append((self._count, value))
        self._count += 1
        if self._candidates[0][0] <= self._count - 1 - self.window:
            self._candidates.popleft()  # fell out of the window
        return self.value

    @property
    def value(self) -> Decimal | None:
        if self._count < self.window:
            return None
        return self._candidates[0][1]


class RollingMin(RollingMax):
    """Minimum of the last `window` values: the same deque with the order reversed."""

    def _beats(self, new: Decimal, old: Decimal) -> bool:
        return new <= old
