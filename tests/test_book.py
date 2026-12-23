"""Unit tests for every matching rule and edge case of the order book."""

from typing import Any

import pytest

from speedbump.book import OrderBook, OrderRejected
from speedbump.orders import Order, Side, Trade

BUY, SELL = Side.BUY, Side.SELL


def limit(order_id: int, trader: str, side: Side, qty: int, price: int) -> Order:
    return Order(order_id, trader, side, qty, price)


def market(order_id: int, trader: str, side: Side, qty: int) -> Order:
    return Order(order_id, trader, side, qty, None)


def fills(trades: list[Trade]) -> list[tuple[str, str, int, int]]:
    """(buyer, seller, quantity, price) for compact assertions."""
    return [(t.buyer, t.seller, t.quantity, t.price) for t in trades]


# ---- the worked example from the spec ------------------------------------------------


def test_spec_example_price_then_time_priority() -> None:
    book = OrderBook()
    book.submit(limit(1, "Alice", SELL, 60, 10000))
    book.submit(limit(2, "Bob", SELL, 50, 10100))
    book.submit(limit(3, "Carol", SELL, 30, 10000))

    result = book.submit(limit(4, "Dave", BUY, 100, 10100))

    assert fills(result.trades) == [
        ("Dave", "Alice", 60, 10000),
        ("Dave", "Carol", 30, 10000),
        ("Dave", "Bob", 10, 10100),
    ]
    assert result.filled == 100
    assert result.rested == 0
    assert book.resting_quantity(2) == 40
    assert book.resting_quantity(1) == 0
    assert book.resting_quantity(3) == 0
    assert book.depth(SELL) == [(10100, 40)]
    assert book.depth(BUY) == []


# ---- limit orders ----------------------------------------------------------------------


def test_non_crossing_limit_order_rests() -> None:
    book = OrderBook()
    result = book.submit(limit(1, "A", BUY, 10, 9900))
    assert result.trades == []
    assert result.rested == 10
    assert book.best_bid() == 9900
    assert book.best_ask() is None


def test_limit_order_partially_fills_then_rests_remainder_at_its_limit() -> None:
    book = OrderBook()
    book.submit(limit(1, "S", SELL, 30, 10000))
    result = book.submit(limit(2, "B", BUY, 100, 10000))
    assert fills(result.trades) == [("B", "S", 30, 10000)]
    assert result.filled == 30
    assert result.rested == 70
    assert book.best_bid() == 10000
    assert book.best_ask() is None
    assert book.resting_quantity(2) == 70


def test_resting_order_partially_filled_keeps_its_place() -> None:
    book = OrderBook()
    book.submit(limit(1, "First", SELL, 50, 10000))
    book.submit(limit(2, "Second", SELL, 50, 10000))
    book.submit(limit(3, "B", BUY, 20, 10000))
    # First is still at the front with 30 left, so it fills before Second.
    result = book.submit(limit(4, "B", BUY, 40, 10000))
    assert fills(result.trades) == [("B", "First", 30, 10000), ("B", "Second", 10, 10000)]


def test_trade_executes_at_resting_price_not_taker_limit() -> None:
    book = OrderBook()
    book.submit(limit(1, "S", SELL, 10, 10000))
    result = book.submit(limit(2, "B", BUY, 10, 10500))
    assert fills(result.trades) == [("B", "S", 10, 10000)]

    book.submit(limit(3, "B2", BUY, 10, 9900))
    result = book.submit(limit(4, "S2", SELL, 10, 9500))
    assert fills(result.trades) == [("B2", "S2", 10, 9900)]


def test_better_price_beats_earlier_time() -> None:
    book = OrderBook()
    book.submit(limit(1, "Early", BUY, 10, 9900))
    book.submit(limit(2, "Better", BUY, 10, 9950))
    result = book.submit(limit(3, "S", SELL, 10, 9900))
    assert fills(result.trades) == [("Better", "S", 10, 9950)]


def test_same_price_fills_in_arrival_order_on_bid_side() -> None:
    book = OrderBook()
    for i, name in enumerate(["B1", "B2", "B3"], start=1):
        book.submit(limit(i, name, BUY, 10, 9900))
    result = book.submit(market(9, "S", SELL, 25))
    assert fills(result.trades) == [
        ("B1", "S", 10, 9900),
        ("B2", "S", 10, 9900),
        ("B3", "S", 5, 9900),
    ]


def test_limit_order_stops_at_its_limit_price() -> None:
    book = OrderBook()
    book.submit(limit(1, "S1", SELL, 10, 10000))
    book.submit(limit(2, "S2", SELL, 10, 10200))
    result = book.submit(limit(3, "B", BUY, 30, 10100))
    assert fills(result.trades) == [("B", "S1", 10, 10000)]
    assert result.rested == 20
    assert book.best_bid() == 10100
    assert book.best_ask() == 10200


def test_order_sweeps_several_levels() -> None:
    book = OrderBook()
    book.submit(limit(1, "S1", SELL, 10, 10000))
    book.submit(limit(2, "S2", SELL, 10, 10001))
    book.submit(limit(3, "S3", SELL, 10, 10002))
    result = book.submit(limit(4, "B", BUY, 25, 10002))
    assert [t.price for t in result.trades] == [10000, 10001, 10002]
    assert book.depth(SELL) == [(10002, 5)]


def test_trade_records_taker_side_and_order_ids() -> None:
    book = OrderBook()
    book.submit(limit(7, "S", SELL, 10, 10000))
    (trade,) = book.submit(limit(8, "B", BUY, 10, 10000)).trades
    assert trade == Trade(10000, 10, buy_order_id=8, sell_order_id=7,
                          buyer="B", seller="S", taker_side=BUY)


# ---- market orders ---------------------------------------------------------------------


def test_market_order_walks_the_book() -> None:
    book = OrderBook()
    book.submit(limit(1, "S1", SELL, 10, 10000))
    book.submit(limit(2, "S2", SELL, 10, 10500))
    result = book.submit(market(3, "B", BUY, 15))
    assert fills(result.trades) == [("B", "S1", 10, 10000), ("B", "S2", 5, 10500)]
    assert result.cancelled == 0


def test_unfilled_market_quantity_is_cancelled_not_rested() -> None:
    book = OrderBook()
    book.submit(limit(1, "S", SELL, 10, 10000))
    result = book.submit(market(2, "B", BUY, 25))
    assert result.filled == 10
    assert result.cancelled == 15
    assert result.rested == 0
    assert book.best_bid() is None
    assert book.resting_quantity(2) == 0


def test_market_order_into_empty_book_is_fully_cancelled() -> None:
    book = OrderBook()
    result = book.submit(market(1, "B", BUY, 10))
    assert result.trades == []
    assert result.cancelled == 10
    assert book.best_bid() is None and book.best_ask() is None


def test_market_sell_hits_bids() -> None:
    book = OrderBook()
    book.submit(limit(1, "B1", BUY, 10, 9900))
    book.submit(limit(2, "B2", BUY, 10, 9800))
    result = book.submit(market(3, "S", SELL, 20))
    assert fills(result.trades) == [("B1", "S", 10, 9900), ("B2", "S", 10, 9800)]


# ---- cancellation ----------------------------------------------------------------------


def test_cancel_removes_resting_order() -> None:
    book = OrderBook()
    book.submit(limit(1, "A", BUY, 10, 9900))
    assert book.cancel(1) == 10
    assert book.best_bid() is None
    assert book.depth(BUY) == []


def test_cancel_partially_filled_order_returns_remaining() -> None:
    book = OrderBook()
    book.submit(limit(1, "S", SELL, 50, 10000))
    book.submit(limit(2, "B", BUY, 20, 10000))
    assert book.cancel(1) == 30


def test_cancel_unknown_filled_or_already_cancelled_returns_zero() -> None:
    book = OrderBook()
    assert book.cancel(123) == 0
    book.submit(limit(1, "S", SELL, 10, 10000))
    book.submit(limit(2, "B", BUY, 10, 10000))  # fully fills order 1
    assert book.cancel(1) == 0
    book.submit(limit(3, "S", SELL, 10, 10000))
    assert book.cancel(3) == 10
    assert book.cancel(3) == 0


def test_cancel_middle_of_queue_preserves_order_of_others() -> None:
    book = OrderBook()
    for i, name in enumerate(["A", "B", "C"], start=1):
        book.submit(limit(i, name, SELL, 10, 10000))
    book.cancel(2)
    result = book.submit(market(9, "X", BUY, 20))
    assert [t.seller for t in result.trades] == ["A", "C"]


def test_cancelled_level_no_longer_best_price() -> None:
    book = OrderBook()
    book.submit(limit(1, "A", BUY, 10, 9950))
    book.submit(limit(2, "B", BUY, 10, 9900))
    book.cancel(1)
    assert book.best_bid() == 9900
    # Re-creating the same price level after it emptied must work (stale heap entries).
    book.submit(limit(3, "C", BUY, 5, 9950))
    assert book.best_bid() == 9950
    assert book.depth(BUY) == [(9950, 5), (9900, 10)]


# ---- spread and depth ------------------------------------------------------------------


def test_spread_and_depth() -> None:
    book = OrderBook()
    assert book.spread() is None
    book.submit(limit(1, "A", BUY, 10, 9990))
    assert book.spread() is None
    book.submit(limit(2, "B", BUY, 5, 9990))
    book.submit(limit(3, "C", SELL, 7, 10010))
    assert book.spread() == 20
    assert book.depth(BUY) == [(9990, 15)]


def test_depth_limits_to_n_levels_best_first() -> None:
    book = OrderBook()
    for i in range(8):
        book.submit(limit(i, "S", SELL, 1, 10000 + i))
        book.submit(limit(100 + i, "B", BUY, 1, 9000 - i))
    assert [p for p, _ in book.depth(SELL, 5)] == [10000, 10001, 10002, 10003, 10004]
    assert [p for p, _ in book.depth(BUY, 5)] == [9000, 8999, 8998, 8997, 8996]


# ---- validation ------------------------------------------------------------------------


@pytest.mark.parametrize("price", [0, -100, 100.5, True])
def test_reject_invalid_limit_price(price: Any) -> None:
    book = OrderBook()
    with pytest.raises(OrderRejected, match="price"):
        book.submit(Order(1, "A", BUY, 10, price))


@pytest.mark.parametrize("qty", [0, -5, 2.5, True])
def test_reject_invalid_quantity(qty: Any) -> None:
    book = OrderBook()
    with pytest.raises(OrderRejected, match="quantity"):
        book.submit(Order(1, "A", BUY, qty, 10000))


def test_reject_invalid_side_and_order_id() -> None:
    book = OrderBook()
    with pytest.raises(OrderRejected, match="side"):
        book.submit(Order(1, "A", "buy", 10, 10000))  # type: ignore[arg-type]
    with pytest.raises(OrderRejected, match="order_id"):
        book.submit(Order("1", "A", BUY, 10, 10000))  # type: ignore[arg-type]


def test_reject_duplicate_order_id_even_after_fill_or_cancel() -> None:
    book = OrderBook()
    book.submit(limit(1, "A", BUY, 10, 9900))
    with pytest.raises(OrderRejected, match="duplicate"):
        book.submit(limit(1, "B", SELL, 10, 10100))
    book.cancel(1)
    with pytest.raises(OrderRejected, match="duplicate"):
        book.submit(limit(1, "B", SELL, 10, 10100))
    book.submit(market(2, "C", BUY, 5))  # fully cancelled market order
    with pytest.raises(OrderRejected, match="duplicate"):
        book.submit(market(2, "C", BUY, 5))


def test_rejected_order_leaves_book_unchanged_and_id_reusable() -> None:
    book = OrderBook()
    book.submit(limit(1, "S", SELL, 10, 10000))
    with pytest.raises(OrderRejected):
        book.submit(Order(2, "B", BUY, 0, 10000))
    assert book.resting_quantity(1) == 10
    # The rejected order was never accepted, so its ID may be used for a corrected order.
    result = book.submit(limit(2, "B", BUY, 10, 10000))
    assert result.filled == 10
