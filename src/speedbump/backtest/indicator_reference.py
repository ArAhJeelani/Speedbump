"""Deliberately simple indicator implementations: recompute everything from scratch.

They are O(n * window) and obviously correct. Tests compare the incremental indicators
in indicators.py against these on random data, and scripts/bench_indicators.py uses them
as the baseline to measure how much the incremental versions save.
Each function returns one entry per input value: None until the window is full.
"""

from collections.abc import Sequence
from decimal import Decimal


def sma(values: Sequence[Decimal], window: int) -> list[Decimal | None]:
    return [None if i + 1 < window else sum(values[i + 1 - window:i + 1], Decimal(0)) / window
            for i in range(len(values))]


def ema(values: Sequence[Decimal], window: int) -> list[Decimal | None]:
    out: list[Decimal | None] = []
    alpha = Decimal(2) / (window + 1)
    current: Decimal | None = None
    for i, value in enumerate(values):
        if i + 1 == window:
            current = sum(values[:window], Decimal(0)) / window
        elif current is not None:
            current = alpha * value + (1 - alpha) * current
        out.append(current)
    return out


def std(values: Sequence[Decimal], window: int) -> list[Decimal | None]:
    out: list[Decimal | None] = []
    for i in range(len(values)):
        if i + 1 < window:
            out.append(None)
            continue
        chunk = values[i + 1 - window:i + 1]
        mean = sum(chunk, Decimal(0)) / window
        # Two-pass formula: subtract the mean first, then square.
        out.append((sum(((x - mean) ** 2 for x in chunk), Decimal(0)) / (window - 1)).sqrt())
    return out


def zscore(values: Sequence[Decimal], window: int) -> list[Decimal | None]:
    out: list[Decimal | None] = []
    for i, s in enumerate(std(values, window)):
        if s is None or s == 0:
            out.append(None)
        else:
            mean = sum(values[i + 1 - window:i + 1], Decimal(0)) / window
            out.append((values[i] - mean) / s)
    return out


def rolling_return(values: Sequence[Decimal], window: int) -> list[Decimal | None]:
    return [None if i < window or values[i - window] == 0
            else values[i] / values[i - window] - 1 for i in range(len(values))]


def rolling_max(values: Sequence[Decimal], window: int) -> list[Decimal | None]:
    return [None if i + 1 < window else max(values[i + 1 - window:i + 1])
            for i in range(len(values))]


def rolling_min(values: Sequence[Decimal], window: int) -> list[Decimal | None]:
    return [None if i + 1 < window else min(values[i + 1 - window:i + 1])
            for i in range(len(values))]
