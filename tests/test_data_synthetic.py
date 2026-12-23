import datetime as dt
from decimal import Decimal
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from speedbump.data.models import PriceAdjustment, build_dataset
from speedbump.data.storage import load_dataset, save_dataset
from speedbump.data.synthetic import generate_synthetic, weekdays

# Recorded from `speedbump data synth --seed 7 --days 1000`. If this changes, the
# generator's output changed: bump its version string rather than editing this value.
GOLDEN_SEED_7_CHECKSUM = "d93a1637329ade840f22f68d534746c783985dd0c100d549fdfa657bead0e7c0"


def test_same_seed_same_data_and_checksum() -> None:
    assert generate_synthetic(seed=7, days=300) == generate_synthetic(seed=7, days=300)


def test_checksum_is_stable_across_runs_and_platforms() -> None:
    # No floats are used, so this value must match on Windows, Linux, and macOS (CI).
    assert generate_synthetic(seed=7, days=1000).metadata.checksum == GOLDEN_SEED_7_CHECKSUM


def test_different_seeds_differ() -> None:
    assert generate_synthetic(seed=1, days=50).bars != generate_synthetic(seed=2, days=50).bars


def test_synthetic_data_is_unmistakably_labelled() -> None:
    m = generate_synthetic(seed=1, days=10).metadata
    assert m.is_synthetic and m.source == "synthetic" and m.symbol.startswith("SYN-")
    assert "seed=1" in m.source_detail
    with pytest.raises(ValueError, match="synthetic data needs"):
        generate_synthetic(seed=1, days=10, symbol="AAPL")


def test_dates_are_weekdays_in_order() -> None:
    days = weekdays(dt.date(2024, 1, 5), 4)  # a Friday
    assert days == [dt.date(2024, 1, 5), dt.date(2024, 1, 8), dt.date(2024, 1, 9),
                    dt.date(2024, 1, 10)]


def test_bad_arguments() -> None:
    with pytest.raises(ValueError):
        generate_synthetic(seed=1, days=0)
    with pytest.raises(ValueError):
        generate_synthetic(seed=1, days=5, volatility_bp=-1)


@settings(max_examples=40)
@given(st.integers(0, 2**32), st.integers(1, 300), st.integers(0, 900))
def test_generated_bars_always_pass_validation(seed: int, days: int, vol: int) -> None:
    ds = generate_synthetic(seed=seed, days=days, volatility_bp=vol)
    for b in ds.bars:
        assert b.low <= min(b.open, b.close) <= max(b.open, b.close) <= b.high
        assert b.low > 0 and b.volume >= 0
        assert b.close == b.close.quantize(Decimal("0.01"))


def test_generated_data_round_trips_through_the_strict_validator(tmp_path: Path) -> None:
    # load_dataset re-parses the saved CSV with the same validator real imports use.
    ds = generate_synthetic(seed=11, days=500, volatility_bp=400)
    assert load_dataset(save_dataset(ds, tmp_path)) == ds


def test_build_dataset_rejects_unsorted_or_empty_bars() -> None:
    bars = generate_synthetic(seed=1, days=3).bars
    with pytest.raises(ValueError, match="increasing"):
        build_dataset("X", "s", "", PriceAdjustment.RAW, False, (bars[1], bars[0]))
    with pytest.raises(ValueError, match="at least one"):
        build_dataset("X", "s", "", PriceAdjustment.RAW, False, ())
