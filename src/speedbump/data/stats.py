"""Descriptive statistics for a dataset, used to sanity-check data before research."""

import datetime as dt
import statistics
from dataclasses import dataclass
from decimal import Decimal
from itertools import pairwise

from speedbump.data.models import MarketDataset

# Weekends and single holidays give gaps of up to 4 calendar days (Thu -> Mon).
SUSPICIOUS_GAP_DAYS = 4


@dataclass(frozen=True, slots=True)
class DatasetStats:
    records: int
    first_date: dt.date
    last_date: dt.date
    first_close: Decimal
    last_close: Decimal
    min_close: Decimal
    min_close_date: dt.date
    max_close: Decimal
    max_close_date: dt.date
    total_return_pct: Decimal
    daily_return_stdev_pct: Decimal | None  # None with fewer than 3 bars
    mean_volume: Decimal
    zero_volume_days: int
    largest_gap_days: int
    suspicious_gaps: int  # gaps longer than a long weekend: possible missing data


def compute_stats(dataset: MarketDataset) -> DatasetStats:
    bars = dataset.bars
    closes = [b.close for b in bars]
    # min()/max() with a key are single O(n) passes.
    low_bar = min(bars, key=lambda b: b.close)
    high_bar = max(bars, key=lambda b: b.close)
    returns = [(b.close / a.close - 1) * 100 for a, b in pairwise(bars)]
    gaps = [(b.date - a.date).days for a, b in pairwise(bars)]
    return DatasetStats(
        records=len(bars),
        first_date=bars[0].date,
        last_date=bars[-1].date,
        first_close=closes[0],
        last_close=closes[-1],
        min_close=low_bar.close,
        min_close_date=low_bar.date,
        max_close=high_bar.close,
        max_close_date=high_bar.date,
        total_return_pct=(closes[-1] / closes[0] - 1) * 100,
        # statistics works on Decimal directly, so no float rounding sneaks in.
        daily_return_stdev_pct=statistics.stdev(returns) if len(returns) >= 2 else None,
        mean_volume=statistics.mean(b.volume for b in bars),
        zero_volume_days=sum(1 for b in bars if b.volume == 0),
        largest_gap_days=max(gaps, default=0),
        suspicious_gaps=sum(1 for g in gaps if g > SUSPICIOUS_GAP_DAYS),
    )
