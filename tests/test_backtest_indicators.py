"""Incremental indicators: hand-calculated examples, edge cases, and agreement with the
simple from-scratch reference implementations on random data."""

from collections.abc import Callable, Sequence
from decimal import Decimal

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from speedbump.backtest import indicator_reference as ref
from speedbump.backtest.indicators import (
    EMA,
    SMA,
    RollingMax,
    RollingMin,
    RollingReturn,
    RollingStd,
    ZScore,
)

Indicator = SMA | EMA | RollingStd | ZScore | RollingReturn | RollingMax


def feed(indicator: Indicator, values: Sequence[int | str]) -> list[Decimal | None]:
    return [indicator.update(Decimal(v)) for v in values]


def D(*values: int | str | None) -> list[Decimal | None]:  # noqa: N802 - reads like a literal
    return [None if v is None else Decimal(v) for v in values]


# ---- hand-calculated examples ----------------------------------------------------------


def test_sma_by_hand() -> None:
    assert feed(SMA(3), [1, 2, 3, 4, 5]) == D(None, None, 2, 3, 4)
    assert feed(SMA(1), [7, 8]) == D(7, 8)


def test_ema_by_hand() -> None:
    # window 3: alpha = 2/4 = 0.5; seed = SMA(2, 4, 6) = 4; then 0.5*8 + 0.5*4 = 6, ...
    assert feed(EMA(3), [2, 4, 6, 8, 12]) == D(None, None, 4, 6, 9)


def test_rolling_std_by_hand() -> None:
    # [2, 4, 6]: mean 4, squared deviations 4 + 0 + 4 = 8, / (3 - 1) = 4, sqrt = 2.
    assert feed(RollingStd(3), [2, 4, 6, 8, 10]) == D(None, None, 2, 2, 2)
    assert feed(RollingStd(2), [6, 6, 6]) == D(None, 0, 0)
    # sqrt(4/3) has no exact decimal form; the one-pass formula may differ from the true
    # value in the 28th digit, so compare with a tolerance (as the reference test does).
    got = feed(RollingStd(3), [4, 6, 6])[-1]
    assert got is not None and abs(got - (Decimal(4) / 3).sqrt()) < Decimal("1e-25")


def test_zscore_by_hand_and_zero_variance() -> None:
    # [4, 6, 2]: mean 4, std 2, latest 2 -> (2 - 4) / 2 = -1.
    assert feed(ZScore(3), [4, 6, 2]) == D(None, None, -1)
    # A flat window has zero spread: the z-score is undefined, not 0 or infinity.
    assert feed(ZScore(3), [5, 5, 5, 5]) == D(None, None, None, None)


def test_rolling_return_by_hand() -> None:
    assert feed(RollingReturn(2), [100, 110, 121, 99]) == D(None, None, "0.21", "-0.1")
    assert feed(RollingReturn(1), [0, 5]) == D(None, None)  # return from 0 is undefined


def test_rolling_max_and_min_by_hand() -> None:
    values = [1, 3, 2, 1, 0, 5]
    assert feed(RollingMax(3), values) == D(None, None, 3, 3, 2, 5)
    assert feed(RollingMin(3), values) == D(None, None, 1, 1, 0, 0)


def test_value_property_matches_last_update() -> None:
    sma = SMA(2)
    assert sma.value is None
    sma.update(Decimal(4))
    sma.update(Decimal(6))
    assert sma.value == Decimal(5)


@pytest.mark.parametrize("make", [SMA, EMA, RollingReturn, RollingMax, RollingMin])
@pytest.mark.parametrize("window", [0, -1, 2.0, True])
def test_invalid_windows_are_rejected(make: Callable[[int], object], window: object) -> None:
    with pytest.raises(ValueError, match="window"):
        make(window)  # type: ignore[arg-type]


def test_std_and_zscore_need_at_least_two_values() -> None:
    for make in (RollingStd, ZScore):
        with pytest.raises(ValueError, match="window"):
            make(1)


# ---- agreement with the reference implementations ---------------------------------------

prices = st.lists(st.integers(0, 50_000).map(lambda c: Decimal(c) / 100), min_size=0, max_size=80)
windows = st.integers(1, 25)


def run(make: Callable[[int], Indicator], values: list[Decimal], window: int) -> list[Decimal | None]:
    indicator = make(window)
    return [indicator.update(v) for v in values]


@settings(max_examples=150, deadline=None)
@given(prices, windows)
def test_exact_indicators_match_reference(values: list[Decimal], window: int) -> None:
    # Same arithmetic in a different order of operations, all exact for these inputs.
    assert run(SMA, values, window) == ref.sma(values, window)
    assert run(EMA, values, window) == ref.ema(values, window)
    assert run(RollingReturn, values, window) == ref.rolling_return(values, window)
    assert run(RollingMax, values, window) == ref.rolling_max(values, window)
    assert run(RollingMin, values, window) == ref.rolling_min(values, window)


def close(a: Sequence[Decimal | None], b: Sequence[Decimal | None], rel: Decimal) -> bool:
    if len(a) != len(b):
        return False
    for x, y in zip(a, b, strict=True):
        if (x is None) != (y is None):
            return False
        if x is not None and y is not None and abs(x - y) > rel * max(abs(y), Decimal(1)):
            return False
    return True


@settings(max_examples=150, deadline=None)
@given(prices, st.integers(2, 25))
def test_std_and_zscore_match_reference(values: list[Decimal], window: int) -> None:
    # One-pass running sums versus two-pass from scratch: equal up to the final rounding
    # of Decimal's 28-digit square root and division.
    assert close(run(RollingStd, values, window), ref.std(values, window), Decimal("1e-20"))
    assert close(run(ZScore, values, window), ref.zscore(values, window), Decimal("1e-15"))
