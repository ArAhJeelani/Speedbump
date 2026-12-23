"""Property-based tests: invariants that must hold for *any* sequence of orders."""

import io
from collections import defaultdict

from hypothesis import given, settings
from hypothesis import strategies as st

from speedbump.book import OrderBook
from speedbump.demo import run_demo
from speedbump.generator import generate_events
from speedbump.orders import Order, Side

# An op is ("limit", side, price, qty), ("market", side, qty), or ("cancel", index).
# A narrow price band makes crossing, partial fills, and shared price levels common.
sides = st.sampled_from([Side.BUY, Side.SELL])
limit_op = st.tuples(st.just("limit"), sides, st.integers(9_995, 10_005), st.integers(1, 50))
market_op = st.tuples(st.just("market"), sides, st.integers(1, 80))
cancel_op = st.tuples(st.just("cancel"), st.integers(0, 200))
ops = st.lists(st.one_of(limit_op, limit_op, market_op, cancel_op), max_size=120)


@settings(max_examples=300)
@given(ops)
def test_invariants_hold_after_every_operation(operations: list[tuple[object, ...]]) -> None:
    book = OrderBook()
    orders: dict[int, Order] = {}
    remaining: dict[int, int] = {}  # our own model of what should be resting
    filled: dict[int, int] = defaultdict(int)
    dropped: dict[int, int] = defaultdict(int)  # market leftovers and cancels
    bought = sold = 0

    for op in operations:
        if op[0] == "cancel":
            assert isinstance(op[1], int)
            target = op[1] % (len(orders) + 1)  # sometimes an id that was never used
            expected = remaining.get(target, 0)
            assert book.cancel(target) == expected
            remaining.pop(target, None)
            dropped[target] += expected
        else:
            order_id = len(orders) + 1
            if op[0] == "limit":
                _, side, price, qty = op
                order = Order(order_id, "t", side, qty, price)  # type: ignore[arg-type]
            else:
                _, side, qty = op
                order = Order(order_id, "t", side, qty, None)  # type: ignore[arg-type]
            orders[order_id] = order
            result = book.submit(order)

            for trade in result.trades:
                buy, sell = orders[trade.buy_order_id], orders[trade.sell_order_id]
                # Trade price respects both limits (market orders accept anything).
                assert buy.price is None or trade.price <= buy.price
                assert sell.price is None or trade.price >= sell.price
                maker = sell if trade.taker_side is Side.BUY else buy
                assert trade.price == maker.price  # executes at the resting price
                remaining[maker.order_id] -= trade.quantity
                if remaining[maker.order_id] == 0:
                    del remaining[maker.order_id]
                filled[trade.buy_order_id] += trade.quantity
                filled[trade.sell_order_id] += trade.quantity
                bought += trade.quantity
                sold += trade.quantity

            if result.rested:
                remaining[order_id] = result.rested
            dropped[order_id] += result.cancelled

        # The book is never crossed.
        bid, ask = book.best_bid(), book.best_ask()
        assert bid is None or ask is None or bid < ask

        # The book holds exactly what our model says should be resting.
        assert {o.order_id: q for o, q in book.resting_orders()} == remaining

    # No shares created or lost: every share of every order is filled, resting, or dropped.
    for order_id, order in orders.items():
        resting = remaining.get(order_id, 0)
        assert order.quantity == filled[order_id] + resting + dropped[order_id]
    assert bought == sold


@given(st.integers(0, 2**32), st.integers(0, 150))
def test_generator_is_deterministic(seed: int, n: int) -> None:
    assert generate_events(seed, n) == generate_events(seed, n)


@settings(max_examples=30)
@given(st.integers(0, 2**32), st.integers(0, 80))
def test_same_seed_gives_identical_demo_output(seed: int, n: int) -> None:
    first, second = io.StringIO(), io.StringIO()
    run_demo(seed, n, delay=0, out=first)
    run_demo(seed, n, delay=0, out=second)
    assert first.getvalue() == second.getvalue()
