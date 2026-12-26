"""Experiment runner: same conditions for every strategy, honest metrics, reproducible files.
Uses synthetic data only (engine checks, not research)."""

import csv
import json
from pathlib import Path

import pytest

from speedbump.backtest.experiment import load_config, run_experiment
from speedbump.cli import main
from speedbump.data.storage import save_dataset
from speedbump.data.synthetic import generate_synthetic

ALL_SEVEN = [
    {"name": "buy-and-hold"}, {"name": "cash"},
    {"name": "random", "params": {"seed": 42}},
    {"name": "trend", "params": {"short_window": 10, "long_window": 40}},
    {"name": "mean-reversion", "params": {"window": 10, "entry_z": "-1.5", "exit_z": "0"}},
    {"name": "momentum", "params": {"lookback": 20}},
    {"name": "breakout", "params": {"entry_window": 20, "exit_window": 10}},
]


def write_config(tmp_path: Path, **overrides: object) -> Path:
    data = tmp_path / "data"
    paths = [save_dataset(generate_synthetic(seed=s, days=600, symbol=f"SYN-{s}"), data)
             for s in (1, 2)]
    config = {"name": "t", "datasets": [str(p) for p in paths], "partition": "validation",
              "capital": "10000", "costs": {"fee_bps": "1", "slippage_bps": "5"},
              "strategies": ALL_SEVEN, **overrides}
    path = tmp_path / "config.json"
    path.write_text(json.dumps(config), encoding="utf-8")
    return path


def test_every_strategy_runs_under_identical_conditions(tmp_path: Path) -> None:
    config = load_config(write_config(tmp_path))
    rows = run_experiment(config)
    assert len(rows) == 14
    for symbol in ("SYN-1", "SYN-2"):
        group = [r for r in rows if r.result.symbol == symbol]
        first = group[0].result
        for row in group:
            r = row.result
            assert r.partition == "validation" and r.costs == config.costs
            assert r.initial_cash_cents == 1_000_000
            assert r.equity_curve[0].date == first.equity_curve[0].date
            assert r.observations == first.observations
            assert r.warmup_used == r.warmup_needed  # enough earlier bars existed
        bh = next(r for r in group if r.label == "buy-and-hold")
        assert bh.excess_vs_benchmark == 0
        cash = next(r for r in group if r.label == "cash").result
        assert cash.sharpe_ratio is None and cash.win_rate is None and cash.exposure == 0


def test_outputs_are_byte_identical_on_rerun(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = write_config(tmp_path)
    assert main(["experiment", str(config), "--out", str(tmp_path / "a")]) == 0
    assert main(["experiment", str(config), "--out", str(tmp_path / "b")]) == 0
    out = capsys.readouterr().out
    assert "SYNTHETIC DATA" in out and "7 strategy configurations" in out
    files_a = sorted(p.relative_to(tmp_path / "a") for p in (tmp_path / "a").rglob("*.*"))
    files_b = sorted(p.relative_to(tmp_path / "b") for p in (tmp_path / "b").rglob("*.*"))
    assert files_a == files_b and len(files_a) > 40
    for rel in files_a:
        assert (tmp_path / "a" / rel).read_bytes() == (tmp_path / "b" / rel).read_bytes()

    summary = json.loads((tmp_path / "a" / "summary.json").read_text())
    assert summary["strategy_configurations_evaluated"] == 7
    assert summary["contains_synthetic_data"] is True
    with (tmp_path / "a" / "summary.csv").open() as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 14
    assert next(r for r in rows if r["strategy"] == "cash")["sharpe_ratio"] == "undefined"
    assert (tmp_path / "a" / "equity_SYN-1.svg").read_text().startswith("<svg")


def test_test_partition_is_refused(tmp_path: Path) -> None:
    for partition in ("test", "all"):
        with pytest.raises(ValueError, match="held-out"):
            load_config(write_config(tmp_path, partition=partition))


def test_duplicate_labels_and_missing_data_are_errors(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    dup = write_config(tmp_path, strategies=[{"name": "cash"}, {"name": "cash"}])
    with pytest.raises(ValueError, match="unique"):
        load_config(dup)
    missing = write_config(tmp_path, datasets=[str(tmp_path / "nope.csv")])
    assert main(["experiment", str(missing)]) == 2  # no fallback data, just an error


def test_committed_configs_are_valid_and_pre_registered() -> None:
    for name in ("synthetic_smoke", "real_etfs", "real_etfs_high_cost"):
        config = load_config(Path(f"experiments/{name}.json"))
        assert config.partition == "validation"
        params = {s.name: s.params for s in config.strategies}
        assert params["trend"] == {"short_window": 50, "long_window": 200, "average": "sma"}
        assert params["mean-reversion"] == {"window": 20, "entry_z": "-2", "exit_z": "0"}
        assert params["momentum"] == {"lookback": 126, "threshold": "0"}
        assert params["breakout"] == {"entry_window": 55, "exit_window": 20}
