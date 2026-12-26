"""Run a strategy on one research partition of a dataset.

The held-out test partition (and "all", which contains it) is refused unless the caller
explicitly sets use_test_set=True. Strategies are developed on train and tuned on
validation; the test set is for one final evaluation, so it must be a deliberate choice.
"""

from speedbump.backtest.costs import CostModel
from speedbump.backtest.engine import run_engine
from speedbump.backtest.results import BacktestResult, summarize
from speedbump.backtest.strategy import Strategy
from speedbump.data.models import Bar, MarketDataset
from speedbump.data.partition import chronological_split

PARTITIONS = ("train", "validation", "test", "all")


class TestSetLocked(ValueError):
    """Raised when the held-out test data is requested without explicit permission."""

    __test__ = False  # not a pytest test class, despite the name


def select_bars(dataset: MarketDataset, partition: str, use_test_set: bool) -> tuple[Bar, ...]:
    if partition not in PARTITIONS:
        raise ValueError(f"unknown partition {partition!r}; choose from {', '.join(PARTITIONS)}")
    if partition in ("test", "all") and not use_test_set:
        raise TestSetLocked(
            f"partition '{partition}' includes the held-out test set; it is locked so it "
            "cannot be used for tuning. Pass use_test_set=True (--use-test-set) only for "
            "the final evaluation."
        )
    if partition == "all":
        return dataset.bars
    split = chronological_split(dataset)
    return {"train": split.train, "validation": split.validation, "test": split.test}[
        partition
    ].bars


def run_backtest(
    dataset: MarketDataset,
    strategy: Strategy,
    initial_cash_cents: int,
    costs: CostModel,
    partition: str = "validation",
    use_test_set: bool = False,
) -> BacktestResult:
    bars = select_bars(dataset, partition, use_test_set)
    run = run_engine(bars, strategy, initial_cash_cents, costs)
    m = dataset.metadata
    return summarize(run, strategy.name, strategy.parameters(), m.symbol, m.checksum,
                     m.is_synthetic, partition, costs)
