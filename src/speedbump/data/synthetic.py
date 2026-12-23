"""Deterministic synthetic OHLCV data for automated tests. NOT market observations.

Every dataset produced here has source 'synthetic', a 'SYN-' symbol and is_synthetic=True,
and the checksum covers those labels. Results computed on it say nothing about whether a
strategy would have made money in a real market.

No floats are used: daily returns are whole basis points drawn with random.randint, and
prices are Decimal. Float maths such as math.exp can differ in the last bit between
operating systems, which would make the same seed give different checksums on Windows
and Linux. Integer draws and Decimal arithmetic are identical everywhere.
"""

import datetime as dt
import random
from decimal import ROUND_HALF_EVEN, Decimal

from speedbump.data.models import (
    SYNTHETIC_SOURCE,
    Bar,
    MarketDataset,
    PriceAdjustment,
    build_dataset,
)

CENT = Decimal("0.01")
BP = Decimal(10_000)  # basis points per 1.00


def _cents(value: Decimal) -> Decimal:
    return max(CENT, value.quantize(CENT, rounding=ROUND_HALF_EVEN))


def weekdays(start: dt.date, count: int) -> list[dt.date]:
    """Mon-Fri dates from start onward. Holidays are not modelled."""
    days: list[dt.date] = []
    day = start
    while len(days) < count:
        if day.weekday() < 5:
            days.append(day)
        day += dt.timedelta(days=1)
    return days


def generate_synthetic(
    seed: int,
    days: int,
    symbol: str = "SYN-RANDOM",
    start: dt.date = dt.date(2020, 1, 1),
    start_price: Decimal = Decimal("100.00"),
    drift_bp: int = 2,
    volatility_bp: int = 100,
) -> MarketDataset:
    """A random walk of daily closes with opens, highs, lows and volumes around it.

    Each day's return is drift_bp plus the sum of three uniform draws in
    [-volatility_bp, volatility_bp]. The sum of three uniforms is bell-shaped with a
    standard deviation of about volatility_bp, which is close enough to normal for tests.
    """
    if days < 1:
        raise ValueError("days must be at least 1")
    if volatility_bp < 0:
        raise ValueError("volatility_bp must be >= 0")
    rng = random.Random(seed)
    gap_bp, wick_bp = volatility_bp // 4, volatility_bp // 2
    prev_close = _cents(start_price)
    bars: list[Bar] = []

    for date in weekdays(start, days):
        ret_bp = drift_bp + sum(rng.randint(-volatility_bp, volatility_bp) for _ in range(3))
        open_ = _cents(prev_close * (BP + rng.randint(-gap_bp, gap_bp)) / BP)
        close = _cents(prev_close * (BP + ret_bp) / BP)
        # Highs and lows stretch beyond the body; both values are already whole cents,
        # so rounding can never pull the high below the body or the low above it.
        high = _cents(max(open_, close) * (BP + rng.randint(0, wick_bp)) / BP)
        low = _cents(min(open_, close) * (BP - rng.randint(0, wick_bp)) / BP)
        volume = Decimal(rng.randint(500_000, 1_500_000) + abs(ret_bp) * 5_000)
        bars.append(Bar(date, open_, high, low, close, volume))
        prev_close = close

    detail = (
        f"speedbump.data.synthetic v1: seed={seed} days={days} start={start} "
        f"start_price={start_price} drift_bp={drift_bp} volatility_bp={volatility_bp}"
    )
    return build_dataset(
        symbol=symbol,
        source=SYNTHETIC_SOURCE,
        source_detail=detail,
        adjustment=PriceAdjustment.RAW,  # no corporate actions are simulated
        is_synthetic=True,
        bars=tuple(bars),
    )
