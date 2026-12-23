"""Dataset statistics and every `speedbump data` command, run through the real CLI."""

import json
from decimal import Decimal
from pathlib import Path

import pytest
from data_helpers import GOOD_ROWS, write_csv

from speedbump.cli import main
from speedbump.data.importer import import_csv
from speedbump.data.models import PriceAdjustment
from speedbump.data.stats import compute_stats
from speedbump.data.storage import metadata_path


def test_stats_on_hand_checked_data(tmp_path: Path) -> None:
    report = import_csv(write_csv(tmp_path, GOOD_ROWS), "generic", "T", source="s",
                        adjustment=PriceAdjustment.RAW)
    assert report.dataset is not None
    s = compute_stats(report.dataset)
    assert s.records == 5
    assert (s.first_close, s.last_close) == (Decimal("100.5"), Decimal("102.75"))
    assert (s.min_close, s.max_close) == (Decimal("99"), Decimal("102.75"))
    assert s.total_return_pct == (Decimal("102.75") / Decimal("100.5") - 1) * 100
    assert s.mean_volume == Decimal(4600) / 5
    assert s.zero_volume_days == 1
    assert s.largest_gap_days == 3 and s.suspicious_gaps == 0  # Fri -> Mon


def run(args: list[str], capsys: pytest.CaptureFixture[str]) -> tuple[int, str]:
    code = main(args)
    return code, capsys.readouterr().out


def test_import_stats_verify_split_workflow(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rows = [f"2024-01-{d:02d},10,11,9,10.5,100" for d in (2, 3, 4, 5, 8, 9, 10, 11, 12, 15)]
    src = write_csv(tmp_path, rows)
    out_dir = tmp_path / "processed"

    code, out = run(["data", "import", str(src), "--symbol", "demo", "--format", "generic",
                     "--source", "hand-made", "--adjustment", "raw", "--retrieved-on",
                     "2026-12-01", "--out", str(out_dir)], capsys)
    assert code == 0 and "Saved 10 bars of DEMO" in out
    dataset = out_dir / "DEMO.csv"

    code, out = run(["data", "stats", str(dataset)], capsys)
    assert code == 0 and "Records:         10" in out and "Retrieved on:    2026-12-01" in out
    assert "SYNTHETIC" not in out

    code, out = run(["data", "verify", str(dataset)], capsys)
    assert code == 0 and out.startswith("OK:")

    code, out = run(["data", "split", str(dataset)], capsys)
    assert code == 0
    assert "train            6   60.0%  2024-01-02  2024-01-09" in out
    assert "validation       2   20.0%  2024-01-10  2024-01-11" in out
    assert "test             2   20.0%  2024-01-12  2024-01-15" in out


def test_synth_command_is_reproducible_and_labelled(tmp_path: Path,
                                                    capsys: pytest.CaptureFixture[str]) -> None:
    outputs = []
    for folder in ("a", "b"):
        code, out = run(["data", "synth", "--seed", "7", "--days", "1000", "--out",
                         str(tmp_path / folder)], capsys)
        assert code == 0 and "SYNTHETIC DATA" in out
        outputs.append((tmp_path / folder / "SYN-RANDOM.csv").read_bytes())
    assert outputs[0] == outputs[1]
    code, out = run(["data", "stats", str(tmp_path / "a" / "SYN-RANDOM.csv")], capsys)
    assert "SYNTHETIC DATA" in out and "Synthetic:       YES" in out


def test_invalid_import_saves_nothing_and_exits_1(tmp_path: Path,
                                                  capsys: pytest.CaptureFixture[str]) -> None:
    src = write_csv(tmp_path, [*GOOD_ROWS, "2024-01-09,10,9,9,10,1"])
    code, out = run(["data", "import", str(src), "--symbol", "x", "--format", "generic",
                     "--source", "s", "--adjustment", "raw", "--out", str(tmp_path / "o")], capsys)
    assert code == 1 and "INVALID" in out and "inconsistent OHLC" in out
    assert not (tmp_path / "o").exists()


def test_validate_command_exit_codes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    good = write_csv(tmp_path, GOOD_ROWS, name="good.csv")
    bad = write_csv(tmp_path, [GOOD_ROWS[0], GOOD_ROWS[0]], name="bad.csv")
    assert run(["data", "validate", str(good), "--format", "generic"], capsys)[0] == 0
    code, out = run(["data", "validate", str(bad), "--format", "generic"], capsys)
    assert code == 1 and "exact duplicate" in out


def test_verify_detects_tampering(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    run(["data", "synth", "--seed", "1", "--days", "30", "--out", str(tmp_path)], capsys)
    path = tmp_path / "SYN-RANDOM.csv"
    meta = json.loads(metadata_path(path).read_text())
    meta["source"] = "tiingo"
    metadata_path(path).write_text(json.dumps(meta))
    code, out = run(["data", "verify", str(path)], capsys)
    assert code == 1 and "INTEGRITY FAILURE" in out


def test_argument_errors_exit_2(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    src = write_csv(tmp_path, GOOD_ROWS)
    assert main(["data", "import", str(src), "--symbol", "x", "--format", "generic"]) == 2
    assert "explicit source" in capsys.readouterr().err
    assert main(["data", "stats", str(tmp_path / "missing.csv")]) == 2
    with pytest.raises(SystemExit):
        main(["data", "import", str(src), "--symbol", "x", "--format", "generic",
              "--start", "2024/01/01"])


def test_formats_command_lists_conventions(capsys: pytest.CaptureFixture[str]) -> None:
    code, out = run(["data", "formats"], capsys)
    assert code == 0
    assert "tiingo-adjusted" in out and "split_and_dividend_adjusted" in out
    assert "you must state it" in out
