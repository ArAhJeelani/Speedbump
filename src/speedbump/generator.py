"""Seeded random order flow around a starting price.

The generator does not look at the book. It only remembers which limit orders it has
sent, and sometimes asks to cancel one of them. Some of those cancels arrive after the
order has already filled; the engine then reports 0 cancelled, as a real exchange would.
"""

import random
from dataclasses import dataclass

from speedbump.orders import Order, Side

TRADERS = ("T01", "T02", "T03", "T04", "T05", "T06", "T07", "T08")


@dataclass(frozen=True, slots=True)
class Cancel:
    order_id: int
    trader: str


Event = Order | Cancel


def generate_events(
    seed: int,
    n_orders: int,
    start_price: int = 10_000,
    cancel_prob: float = 0.25,
    market_prob: float = 0.15,
) -> list[Event]:
    """Return n_orders new orders, with cancels interleaved between them.

    A private random.Random(seed) is used, so global random state never leaks in and
    the same arguments always give the same list.
    """
    rng = random.Random(seed)
    events: list[Event] = []
    live: list[Order] = []  # limit orders sent and not yet cancelled by us
    reference = start_price
    next_id = 1

    while next_id <= n_orders:
        if live and rng.random() < cancel_prob:
            victim = live.pop(rng.randrange(len(live)))
            events.append(Cancel(victim.order_id, victim.trader))
            continue

        # A slow +/-1 cent random walk so the book drifts instead of sitting still.
        reference = max(100, reference + rng.choice((-1, 0, 1)))
        side = rng.choice((Side.BUY, Side.SELL))
        trader = rng.choice(TRADERS)

        if rng.random() < market_prob:
            order = Order(next_id, trader, side, 10 * rng.randint(1, 5), None)
        else:
            # Mostly passive prices a few cents away from the reference; a negative
            # offset makes the order marketable, which is what creates trades.
            offset = rng.randint(-3, 10)
            price = reference - offset if side is Side.BUY else reference + offset
            order = Order(next_id, trader, side, 10 * rng.randint(1, 10), max(1, price))
            live.append(order)

        events.append(order)
        next_id += 1

    return events
