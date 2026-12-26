"""Benchmark the backtesting engine on reproducible synthetic datasets.

Run:  python scripts/bench_backtest.py            (timings + peak memory)
      python scripts/bench_backtest.py --profile  (where the time goes, 100k bars)

These are SYNTHETIC engine-speed measurements: they say how fast the engine replays
bars, nothing about whether any strategy makes money. Only the engine is timed; data
generation is excluded. Uses the system clock, which is fine for a benchmark.
"""

import argparse
import cProfile
import os
import platform
import pstats
import statistics
import sys
import time
import tracemalloc
from collections.abc import Callable
from decimal import Decimal

from speedbump.backtest.costs import CostModel
from speedbump.backtest.engine import run_engine
from speedbump.backtest.signals import Breakout, MeanReversion, Momentum, TrendFollowing
from speedbump.backtest.strategy import BuyAndHold, RandomTrader, Strategy
from speedbump.data.models import Bar
from speedbump.data.synthetic import generate_synthetic

SIZES = (1_000, 10_000, 100_000)
RUNS = 5
CAPITAL = 1_000_000
COSTS = CostModel(fee_fixed_cents=100, fee_bps=Decimal(1), slippage_bps=Decimal(5))
STRATEGIES: dict[str, Callable[[], Strategy]] = {
    "buy-and-hold": BuyAndHold,
    "random(p=0.05)": lambda: RandomTrader(seed=1, trade_probability=0.05),
    "trend(50/200)": TrendFollowing,
    "mean-rev(20)": MeanReversion,
    "momentum(126)": Momentum,
    "breakout(55/20)": Breakout,
}


def time_runs(bars: tuple[Bar, ...], make: Callable[[], Strategy]) -> list[float]:
    times = []
    for _ in range(RUNS):
        strategy = make()  # fresh strategy each run so results are identical
        start = time.perf_counter()
        run_engine(bars, strategy, CAPITAL, COSTS)
        times.append(time.perf_counter() - start)
    return times


def peak_memory_mib(bars: tuple[Bar, ...], make: Callable[[], Strategy]) -> float:
    # tracemalloc counts Python allocations made during the run (not the input bars,
    # which already exist), so this is the engine's own working memory.
    tracemalloc.start()
    run_engine(bars, make(), CAPITAL, COSTS)
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return peak / 2**20


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--profile", action="store_true")
    args = parser.parse_args()

    print(f"Python {sys.version.split()[0]} on {platform.platform()}")
    print(f"CPU: {platform.processor() or 'unknown'} ({os.cpu_count()} logical cores)")
    print(f"Costs: {COSTS}; {RUNS} timed runs per row, median reported")
    print("SYNTHETIC benchmark data (generate_synthetic seed=1): engine speed only.\n")

    if args.profile:
        bars = generate_synthetic(seed=1, days=SIZES[-1]).bars
        profiler = cProfile.Profile()
        profiler.runcall(run_engine, bars, RandomTrader(seed=1), CAPITAL, COSTS)
        pstats.Stats(profiler).sort_stats("cumulative").print_stats(12)
        return

    print(f"{'bars':>8}  {'strategy':<15} {'median ms':>10} {'bars/s':>11} "
          f"{'min..max ms':>17} {'peak MiB':>9}")
    for size in SIZES:
        bars = generate_synthetic(seed=1, days=size).bars
        for label, make in STRATEGIES.items():
            times = time_runs(bars, make)
            median = statistics.median(times)
            spread = f"{min(times) * 1000:.1f}..{max(times) * 1000:.1f}"
            print(f"{size:>8,}  {label:<15} {median * 1000:>10.1f} {size / median:>11,.0f} "
                  f"{spread:>17} {peak_memory_mib(bars, make):>9.2f}")


if __name__ == "__main__":
    main()
