"""Benchmark incremental indicators against the from-scratch reference versions.

Run:  python scripts/bench_indicators.py

Both compute the full indicator series for the same synthetic closing prices. The
reference recomputes every window from scratch (O(n * window)); the incremental version
updates running state (O(n), amortized for rolling max). The two outputs are compared
before timing, so the speed-up is between implementations that give the same answers.
Uses the system clock, which is fine for a benchmark.
"""

import os
import platform
import statistics
import sys
import time
from collections.abc import Callable
from decimal import Decimal

from speedbump.backtest import indicator_reference as ref
from speedbump.backtest.indicators import SMA, RollingMax, RollingStd
from speedbump.data.synthetic import generate_synthetic

N = 10_000
WINDOWS = (20, 200)
RUNS = 3

Series = list[Decimal | None]


def incremental(make: Callable[[int], SMA | RollingStd | RollingMax]) -> Callable[
        [list[Decimal], int], Series]:
    def run(values: list[Decimal], window: int) -> Series:
        indicator = make(window)
        return [indicator.update(v) for v in values]
    return run


CASES: dict[str, tuple[Callable[[list[Decimal], int], Series],
                       Callable[[list[Decimal], int], Series]]] = {
    "SMA": (incremental(SMA), ref.sma),
    "rolling std": (incremental(RollingStd), ref.std),
    "rolling max": (incremental(RollingMax), ref.rolling_max),
}


def median_seconds(fn: Callable[[list[Decimal], int], Series], values: list[Decimal],
                   window: int) -> float:
    times = []
    for _ in range(RUNS):
        start = time.perf_counter()
        fn(values, window)
        times.append(time.perf_counter() - start)
    return statistics.median(times)


def agree(a: Series, b: Series) -> bool:
    return all((x is None and y is None) or (x is not None and y is not None
                                             and abs(x - y) <= Decimal("1e-18"))
               for x, y in zip(a, b, strict=True))


def main() -> None:
    print(f"Python {sys.version.split()[0]} on {platform.platform()}")
    print(f"CPU: {platform.processor() or 'unknown'} ({os.cpu_count()} logical cores)")
    print(f"{N:,} SYNTHETIC closes (generate_synthetic seed=1); {RUNS} runs, median.\n")
    values = [b.close for b in generate_synthetic(seed=1, days=N).bars]
    print(f"{'indicator':<12} {'window':>6} {'incremental ms':>15} {'reference ms':>13} "
          f"{'speed-up':>9}")
    for name, (fast, slow) in CASES.items():
        for window in WINDOWS:
            if not agree(fast(values, window), slow(values, window)):
                raise SystemExit(f"{name} window {window}: implementations disagree")
            t_fast = median_seconds(fast, values, window)
            t_slow = median_seconds(slow, values, window)
            print(f"{name:<12} {window:>6} {t_fast * 1000:>15.1f} {t_slow * 1000:>13.1f} "
                  f"{t_slow / t_fast:>8.1f}x")


if __name__ == "__main__":
    main()
