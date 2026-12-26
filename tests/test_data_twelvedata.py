"""Twelve Data download, tested with fake responses (no network, no API key needed).

The response shape below copies the format verified against the live API with its public
demo key; the numbers are made up for the test and are not market data.
"""

import datetime as dt
import json
from pathlib import Path

import pytest

from speedbump.cli import main
from speedbump.data import cli as data_cli
from speedbump.data.models import PriceAdjustment
from speedbump.data.storage import load_dataset
from speedbump.data.twelvedata import (
    KEY_ENV,
    MAX_ROWS,
    ProviderError,
    api_key,
    build_url,
    download,
    load_universe,
    parse_response,
)

WHEN = dt.datetime(2026, 12, 25, 12, 0, 0, tzinfo=dt.UTC)
START, END = dt.date(2024, 1, 1), dt.date(2024, 1, 31)


def response(rows: list[tuple[str, str, str, str, str, str]]) -> bytes:
    values = [dict(zip(("datetime", "open", "high", "low", "close", "volume"), r, strict=True))
              for r in reversed(rows)]  # the API sends newest first
    return json.dumps({"meta": {"symbol": "TEST", "interval": "1day"}, "values": values,
                       "status": "ok"}).encode()


GOOD = response([
    ("2024-01-02", "100.5", "101.25", "99.75", "100.98999", "1200"),
    ("2024-01-03", "101", "102", "100", "101.5", "1300"),
    ("2024-01-05", "101.5", "103", "101", "102.75", "900"),
])


def fake(body: bytes) -> tuple[list[str], "object"]:
    calls: list[str] = []

    def fetch(url: str) -> bytes:
        calls.append(url)
        return body

    return calls, fetch


def test_download_validates_saves_raw_and_records_provenance(tmp_path: Path) -> None:
    calls, fetch = fake(GOOD)
    report = download("tst", START, END, tmp_path, key="secret-key", fetch=fetch,  # type: ignore[arg-type]
                      retrieved_at=WHEN)
    m = report.dataset.metadata
    assert (m.symbol, m.source, m.is_synthetic) == ("TST", "twelvedata", False)
    assert m.adjustment is PriceAdjustment.SPLIT_AND_DIVIDEND_ADJUSTED
    assert m.retrieved_on == "2026-12-25T12:00:00+00:00"
    assert "adjust=all" in m.source_detail and m.raw_file_sha256 is not None
    assert [b.date.day for b in report.dataset.bars] == [2, 3, 5]  # sorted oldest first
    assert str(report.dataset.bars[0].close) == "100.98999"  # Decimal, digits kept
    assert report.missing_weekdays == 1  # 2024-01-04 has no bar
    assert report.raw_path.read_bytes() == GOOD
    assert load_dataset(report.path) == report.dataset  # saved and checksum-verified
    assert "apikey=secret-key" in calls[0] and "adjust=all" in calls[0]
    for path in (report.raw_path, report.path):
        assert "secret-key" not in path.read_text(encoding="utf-8")


def test_adjustment_choices_map_to_metadata(tmp_path: Path) -> None:
    _, fetch = fake(GOOD)
    raw = download("TST", START, END, tmp_path, adjust="none", key="k", fetch=fetch,  # type: ignore[arg-type]
                   retrieved_at=WHEN)
    assert raw.dataset.metadata.adjustment is PriceAdjustment.RAW
    with pytest.raises(ValueError, match="adjust"):
        download("TST", START, END, tmp_path, adjust="dividends-only", key="k",
                 fetch=fetch, retrieved_at=WHEN)  # type: ignore[arg-type]


def test_error_responses_raise_and_save_nothing(tmp_path: Path) -> None:
    error = json.dumps({"code": 401, "message": "**apikey** parameter is incorrect",
                        "status": "error"}).encode()
    for body, match in ((error, "401"), (b"<html>", "not JSON"),
                        (json.dumps({"status": "ok", "values": []}).encode(), "no price rows")):
        _, fetch = fake(body)
        with pytest.raises(ProviderError, match=match):
            download("TST", START, END, tmp_path, key="k", fetch=fetch,  # type: ignore[arg-type]
                     retrieved_at=WHEN)
    assert not (tmp_path / "processed").exists()


def test_invalid_downloaded_rows_are_refused(tmp_path: Path) -> None:
    bad = response([("2024-01-02", "100", "99", "101", "100", "10")])  # high below low
    _, fetch = fake(bad)
    with pytest.raises(ProviderError, match="failed validation"):
        download("TST", START, END, tmp_path, key="k", fetch=fetch,  # type: ignore[arg-type]
                 retrieved_at=WHEN)
    assert not (tmp_path / "processed").exists()


def test_possible_truncation_is_warned(tmp_path: Path) -> None:
    day = dt.date(2000, 1, 3)
    rows = []
    while len(rows) < MAX_ROWS:
        if day.weekday() < 5:
            rows.append((day.isoformat(), "10", "11", "9", "10", "100"))
        day += dt.timedelta(days=1)
    _, fetch = fake(response(rows))
    report = download("TST", dt.date(2000, 1, 1), day, tmp_path, key="k",
                      fetch=fetch, retrieved_at=WHEN)  # type: ignore[arg-type]
    assert any("truncated" in w for w in report.warnings)


def test_missing_key_is_an_explicit_blocker() -> None:
    with pytest.raises(ProviderError, match="no substitute data"):
        api_key({})
    assert api_key({KEY_ENV: " abc "}) == "abc"


def test_parse_response_sorts_and_url_has_parameters() -> None:
    assert [r["datetime"] for r in parse_response(GOOD)] == [
        "2024-01-02", "2024-01-03", "2024-01-05"]
    url = build_url("SPY", START, END, "splits", "k")
    assert "symbol=SPY" in url and "start_date=2024-01-01" in url and "outputsize=5000" in url


def test_cli_download_without_key_is_blocked(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv(KEY_ENV, raising=False)
    code = main(["data", "download", "SPY", "--start", "2024-01-01", "--end", "2024-02-01",
                 "--data-dir", str(tmp_path)])
    assert code == 1 and "BLOCKED" in capsys.readouterr().out
    assert not any(tmp_path.iterdir())  # nothing written, nothing substituted


def test_cli_download_with_fake_provider(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv(KEY_ENV, "secret-key")
    monkeypatch.setattr(data_cli, "REQUEST_PAUSE_SECONDS", 0)
    _, fetch = fake(GOOD)

    def fake_download(*args: object, **kwargs: object) -> object:
        kwargs["fetch"] = fetch
        return download(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(data_cli, "download", fake_download)
    code = main(["data", "download", "AAA", "BBB", "--start", "2024-01-01",
                 "--end", "2024-01-31", "--data-dir", str(tmp_path)])
    out = capsys.readouterr().out
    assert code == 0 and out.count("Saved 3 bars") == 2 and "secret-key" not in out


def test_committed_universe_file_loads() -> None:
    universe = load_universe(Path("experiments/universe.json"))
    assert universe.symbols == ("SPY", "QQQ", "IWM", "EFA", "EEM", "TLT", "GLD")
    assert (universe.start, universe.end, universe.adjust) == (
        dt.date(2010, 1, 1), dt.date(2025, 12, 31), "all")
