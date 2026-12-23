import pytest

from speedbump.book import OrderRejected
from speedbump.generator import generate_events
from speedbump.orders import Side
from speedbump.session import Session, parse_dollars, parse_quantity


@pytest.mark.parametrize(
    ("text", "cents"),
    [("100", 10000), ("100.05", 10005), ("100.5", 10050), (" 0.01 ", 1), ("100.10", 10010)],
)
def test_parse_dollars_is_exact(text: str, cents: int) -> None:
    assert parse_dollars(text) == cents


@pytest.mark.parametrize("text", ["", "abc", "-1", "1.234", "1e3", "$100", "1,000"])
def test_parse_dollars_rejects_bad_text(text: str) -> None:
    with pytest.raises(ValueError):
        parse_dollars(text)


def test_parse_quantity() -> None:
    assert parse_quantity(" 30 ") == 30
    with pytest.raises(ValueError, match="whole number"):
        parse_quantity("2.5")


def test_manual_orders_match_and_ids_increase() -> None:
    s = Session()
    s.place("Alice", Side.SELL, 60, 10000)
    message = s.place("Dave", Side.BUY, 100, 10000)
    assert "1 trade(s), filled 60, rested 40" in message
    assert s.book.resting_quantity(2) == 40
    assert s.stats.trades == 1 and s.stats.volume == 60
    assert [t.seller for t in s.trades] == ["Alice"]


def test_rejected_manual_order_does_not_use_up_an_id() -> None:
    s = Session()
    with pytest.raises(OrderRejected):
        s.place("me", Side.BUY, 0, 10000)
    s.place("me", Side.BUY, 10, 10000)
    assert s.book.resting_quantity(1) == 10


def test_cancel_reports_outcome() -> None:
    s = Session()
    s.place("me", Side.BUY, 10, 9900)
    assert s.cancel(1).endswith("cancelled 10")
    assert s.cancel(1).endswith("nothing resting")


def test_loaded_flow_is_shifted_past_existing_ids() -> None:
    s = Session()
    s.place("me", Side.BUY, 10, 9000)
    s.place("me", Side.SELL, 10, 11000)
    queued = s.load_flow(seed=5, n_orders=50)
    assert queued == len(generate_events(5, 50))
    while s.step() is not None:  # would raise OrderRejected on any duplicate ID
        pass
    # Manual orders placed after loading also get fresh IDs.
    s.place("me", Side.BUY, 1, 100)
    assert s.next_id == 2 + 50 + 2


def test_stepping_flow_matches_the_terminal_demo() -> None:
    import io

    from speedbump.demo import run_demo

    s = Session()
    s.load_flow(seed=42, n_orders=200)
    while s.step() is not None:
        pass
    demo_stats = run_demo(seed=42, n_orders=200, delay=0, out=io.StringIO())
    assert s.stats == demo_stats


def test_step_with_nothing_queued_returns_none() -> None:
    assert Session().step() is None
