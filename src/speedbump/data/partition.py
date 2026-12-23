"""Chronological train / validation / test splits for time-series research.

Random splitting is deliberately not offered. With prices, a random split can put days
from 2023 in the training set and days from 2021 in the test set, so a strategy would be
tuned on information from after the period it is tested on. Splitting by time keeps the
test set strictly later than everything used for training and tuning.
"""

from speedbump.data.models import MarketDataset, Partition, ResearchSplit


def chronological_split(
    dataset: MarketDataset, train_pct: int = 60, validation_pct: int = 20
) -> ResearchSplit:
    """Split by position in time: the oldest train_pct% of bars, then validation_pct%,
    then the rest as the held-out test set.

    Percentages are integers so sizes come from exact integer arithmetic: with floats,
    0.7 * 10 is 7.000000000000001, and similar errors can move a boundary by one bar.
    """
    test_pct = 100 - train_pct - validation_pct
    if min(train_pct, validation_pct, test_pct) <= 0:
        raise ValueError("train, validation and test percentages must all be positive")
    bars = dataset.bars
    n = len(bars)
    n_train = n * train_pct // 100
    n_validation = n * validation_pct // 100
    if n_train == 0 or n_validation == 0 or n - n_train - n_validation == 0:
        raise ValueError(f"{n} bars is too few to give every partition at least one bar")

    # Slicing one sorted tuple at two cut points guarantees the partitions are
    # contiguous, ordered, and share no bar.
    cut1, cut2 = n_train, n_train + n_validation
    return ResearchSplit(
        dataset_checksum=dataset.metadata.checksum,
        train=Partition("train", bars[:cut1]),
        validation=Partition("validation", bars[cut1:cut2]),
        test=Partition("test", bars[cut2:]),
    )
