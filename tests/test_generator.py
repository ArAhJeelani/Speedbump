from speedbump.book import OrderBook
from speedbump.generator import Cancel, generate_events
from speedbump.orders import Order


def test_produces_requested_number_of_new_orders_with_unique_ids() -> None:
    events = generate_events(seed=1, n_orders=500)
    orders = [e for e in events if isinstance(e, Order)]
    assert len(orders) == 500
    assert [o.order_id for o in orders] == list(range(1, 501))


def test_different_seeds_give_different_flow() -> None:
    assert generate_events(1, 100) != generate_events(2, 100)


def test_cancels_only_target_earlier_limit_orders() -> None:
    sent: set[int] = set()
    for event in generate_events(seed=7, n_orders=500):
        if isinstance(event, Cancel):
            assert event.order_id in sent
        elif not event.is_market:
            sent.add(event.order_id)


def test_mix_contains_every_event_kind_and_prices_stay_valid() -> None:
    events = generate_events(seed=3, n_orders=1000)
    orders = [e for e in events if isinstance(e, Order)]
    assert any(isinstance(e, Cancel) for e in events)
    assert any(o.is_market for o in orders)
    assert all(o.price is None or o.price > 0 for o in orders)
    assert all(o.quantity > 0 for o in orders)


def test_every_generated_order_is_accepted_and_some_trade() -> None:
    book = OrderBook()
    traded = 0
    for event in generate_events(seed=11, n_orders=1000):
        if isinstance(event, Cancel):
            book.cancel(event.order_id)
        else:
            traded += book.submit(event).filled  # raises OrderRejected if invalid
    assert traded > 0
