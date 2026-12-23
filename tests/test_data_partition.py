import pytest
from hypothesis import given
from hypothesis import strategies as st

from speedbump.data.partition import chronological_split
from speedbump.data.synthetic import generate_synthetic


def test_default_split_is_60_20_20_in_time_order() -> None:
    ds = generate_synthetic(seed=1, days=1000)
    split = chronological_split(ds)
    assert [len(p) for p in split.partitions()] == [600, 200, 200]
    assert split.train.end < split.validation.start
    assert split.validation.end < split.test.start
    assert split.dataset_checksum == ds.metadata.checksum


def test_rounding_leftovers_go_to_the_test_set() -> None:
    split = chronological_split(generate_synthetic(seed=1, days=7))
    # 7 * 60 // 100 = 4, 7 * 20 // 100 = 1, the remaining 2 are held out.
    assert [len(p) for p in split.partitions()] == [4, 1, 2]


def test_custom_percentages() -> None:
    split = chronological_split(generate_synthetic(seed=1, days=100), 70, 15)
    assert [len(p) for p in split.partitions()] == [70, 15, 15]


@pytest.mark.parametrize(("train", "validation"), [(80, 20), (0, 50), (60, 0), (90, 20)])
def test_every_partition_must_get_a_positive_share(train: int, validation: int) -> None:
    with pytest.raises(ValueError, match="positive"):
        chronological_split(generate_synthetic(seed=1, days=100), train, validation)


def test_too_few_bars_is_an_error_not_an_empty_partition() -> None:
    with pytest.raises(ValueError, match="too few"):
        chronological_split(generate_synthetic(seed=1, days=4))


@given(st.integers(5, 400), st.integers(1, 98), st.integers(1, 98))
def test_partitions_never_overlap_and_cover_everything_in_order(
    n: int, train: int, validation: int
) -> None:
    if train + validation >= 100:
        return
    ds = generate_synthetic(seed=n, days=n)
    try:
        split = chronological_split(ds, train, validation)
    except ValueError:
        return  # too small for these percentages: refused rather than silently empty
    parts = split.partitions()
    joined = tuple(bar for p in parts for bar in p.bars)
    assert joined == ds.bars  # complete and in the original time order
    dates = [{b.date for b in p.bars} for p in parts]
    assert not (dates[0] & dates[1] or dates[1] & dates[2] or dates[0] & dates[2])
    assert all(len(p) > 0 for p in parts)
    assert parts[0].end < parts[1].start and parts[1].end < parts[2].start
