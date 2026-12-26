"""End-to-end: saved dataset -> backtest CLI -> JSON and CSV results."""

import csv
import json
from decimal import Decimal
from pathlib import Path

import pytest

from speedbump.backtest.costs import CostModel
from speedbump.backtest.registry import make_strategy
from speedbump.backtest.runner import TestSetLocked, run_backtest, select_bars
from speedbump.backtest.strategy import CashOnly
from speedbump.cli import main
from speedbump.data.storage import metadata_path, save_dataset
from speedbump.data.synthetic import generate_synthetic


@pytest.fixture
def dataset_path(tmp_path: Path) -> Path:
    return save_dataset(generate_synthetic(seed=7, days=500), tmp_path / "data")


def test_partitions_and_test_set_lock() -> None:
    ds = generate_synthetic(seed=1, days=100)
    assert len(select_bars(ds, "train", False)) == 60
    assert len(select_bars(ds, "validation", False)) == 20
    for locked in ("test", "all"):
        with pytest.raises(TestSetLocked):
            select_bars(ds, locked, False)
    assert len(select_bars(ds, "test", True)) == 20
    assert len(select_bars(ds, "all", True)) == 100
    with pytest.raises(ValueError, match="unknown partition"):
        select_bars(ds, "future", True)


def test_result_records_provenance() -> None:
    ds = generate_synthetic(seed=1, days=100)
    r = run_backtest(ds, make_strategy("random", seed=4), 1_000_000, CostModel(), "train")
    assert r.dataset_checksum == ds.metadata.checksum and r.is_synthetic
    assert r.partition == "train" and r.observations == 60
    assert r.parameters == {"seed": 4, "trade_probability": 0.05} and r.seed == 4
    assert run_backtest(ds, CashOnly(), 1_000_000, CostModel()).seed is None


def test_make_strategy_rules() -> None:
    with pytest.raises(ValueError, match="explicit --seed"):
        make_strategy("random")
    with pytest.raises(ValueError, match="unknown strategy"):
        make_strategy("neural-net")  # out of scope by design
    assert make_strategy("momentum").name == "momentum"  # implemented in Phase 3
    with pytest.raises(ValueError):
        make_strategy("random", seed=1, trade_probability=1.5)


def test_cli_end_to_end_writes_reproducible_json_and_csv(
    tmp_path: Path, dataset_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    args = ["backtest", str(dataset_path), "--strategy", "random", "--seed", "3",
            "--capital", "25000", "--fee", "1.50", "--fee-bps", "2", "--slippage-bps", "5"]
    assert main([*args, "--out", str(tmp_path / "a")]) == 0
    out = capsys.readouterr().out
    assert "SYNTHETIC DATA" in out and "Net return:" in out
    assert main([*args, "--out", str(tmp_path / "b")]) == 0

    name = "SYN-RANDOM_random_validation_seed3"
    for suffix in (".json", "_equity.csv", "_trades.csv"):
        a, b = tmp_path / "a" / f"{name}{suffix}", tmp_path / "b" / f"{name}{suffix}"
        assert a.read_bytes() == b.read_bytes(), suffix  # byte-identical replay

    data = json.loads((tmp_path / "a" / f"{name}.json").read_text())
    assert data["seed"] == 3 and data["dataset"]["is_synthetic"] is True
    assert data["dataset"]["checksum_sha256"] == json.loads(
        metadata_path(dataset_path).read_text())["checksum_sha256"]
    assert data["summary"]["starting_value"] == "25000.00"
    assert data["costs"] == {"execution": "signal at close of day t, fill at open of day t+1",
                             "fee_bps": "2", "fee_fixed": "1.50", "slippage_bps": "5"}

    with (tmp_path / "a" / f"{name}_equity.csv").open() as f:
        equity = list(csv.DictReader(f))
    assert len(equity) == data["dataset"]["observations"] == 100
    assert equity[-1]["equity"] == data["summary"]["ending_value"]
    with (tmp_path / "a" / f"{name}_trades.csv").open() as f:
        trades = list(csv.DictReader(f))
    assert len(trades) == data["summary"]["trades"]
    fees = sum(Decimal(t["fee"]) for t in trades)
    assert str(fees) == data["summary"]["total_fees"]


def test_cli_refuses_test_set_without_flag(
    tmp_path: Path, dataset_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    base = ["backtest", str(dataset_path), "--strategy", "cash", "--out", str(tmp_path / "r")]
    assert main([*base, "--partition", "test"]) == 2
    assert "LOCKED" in capsys.readouterr().err
    assert not (tmp_path / "r").exists()
    assert main([*base, "--partition", "test", "--use-test-set"]) == 0


def test_cli_argument_and_integrity_errors(
    tmp_path: Path, dataset_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["backtest", str(dataset_path), "--strategy", "random"]) == 2
    assert "explicit --seed" in capsys.readouterr().err
    assert main(["backtest", str(dataset_path), "--strategy", "cash", "--capital", "0"]) == 2
    for bad in (["--fee", "-1"], ["--slippage-bps", "abc"], ["--capital", "1.234"]):
        with pytest.raises(SystemExit):
            main(["backtest", str(dataset_path), "--strategy", "cash", *bad])

    dataset_path.write_text(dataset_path.read_text().replace("2020-01-01", "2019-12-31"))
    assert main(["backtest", str(dataset_path), "--strategy", "cash"]) == 1
    assert "INTEGRITY FAILURE" in capsys.readouterr().out
