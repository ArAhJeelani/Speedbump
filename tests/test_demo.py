import io
import subprocess
import sys

import pytest

from speedbump.cli import main
from speedbump.demo import CLEAR_SCREEN, run_demo


def test_demo_shows_book_trades_spread_and_summary() -> None:
    out = io.StringIO()
    stats = run_demo(seed=42, n_orders=200, delay=0, out=out)
    text = out.getvalue()
    for heading in ("BIDS", "ASKS", "Spread:", "Recent trades", "Summary", "Final spread:"):
        assert heading in text
    assert stats.limit_orders + stats.market_orders == 200
    assert f"Trades:        {stats.trades}" in text


def test_delay_redraws_every_event_and_sleeps_between() -> None:
    out = io.StringIO()
    naps: list[float] = []
    run_demo(seed=1, n_orders=10, delay=0.5, out=out, sleep=naps.append)
    frames = out.getvalue().count(CLEAR_SCREEN)
    assert frames == len(naps) >= 10
    assert set(naps) == {0.5}


def test_cli_rejects_negative_arguments() -> None:
    with pytest.raises(SystemExit):
        main(["demo", "--orders", "-1"])
    with pytest.raises(SystemExit):
        main(["demo", "--delay", "-1"])


def test_python_dash_m_runs_twice_with_identical_output() -> None:
    cmd = [sys.executable, "-m", "speedbump", "demo", "--seed", "42", "--orders", "200"]
    first = subprocess.run(cmd, capture_output=True, text=True, check=True)
    second = subprocess.run(cmd, capture_output=True, text=True, check=True)
    assert first.stdout == second.stdout
    assert "Summary" in first.stdout
