"""An interactive trading session: the logic behind the GUI, with no GUI code in it.

Keeping this separate means the behaviour can be tested without a display, and the
window code only has to read state and forward button clicks.
"""

import re
from collections import deque
from dataclasses import dataclass, field, replace

from speedbump.book import OrderBook
from speedbump.demo import Stats, apply, describe
from speedbump.generator import Cancel, Event, generate_events
from speedbump.orders import Order, Side, Trade

_DOLLARS = re.compile(r"^\s*(\d+)(?:\.(\d{1,2}))?\s*$")
MAX_TRADES_KEPT = 200


def parse_dollars(text: str) -> int:
    """Turn user text like '100.05' into integer cents (10005) without touching floats,
    because float('100.05') * 100 is 10004.999999999998."""
    match = _DOLLARS.match(text)
    if match is None:
        raise ValueError(f"price must look like 100 or 100.05, got {text!r}")
    whole, frac = match.groups()
    return int(whole) * 100 + int((frac or "0").ljust(2, "0"))


def parse_quantity(text: str) -> int:
    try:
        return int(text.strip())
    except ValueError:
        raise ValueError(f"quantity must be a whole number, got {text!r}") from None


@dataclass
class Session:
    book: OrderBook = field(default_factory=OrderBook)
    stats: Stats = field(default_factory=Stats)
    trades: deque[Trade] = field(default_factory=lambda: deque(maxlen=MAX_TRADES_KEPT))
    pending: deque[Event] = field(default_factory=deque)  # generated flow not yet sent
    next_id: int = 1

    def place(self, trader: str, side: Side, quantity: int, price: int | None) -> str:
        """Send a manual order. Raises OrderRejected if the engine refuses it; the ID
        is only used up when the order is accepted."""
        order = Order(self.next_id, trader, side, quantity, price)
        outcome = apply(self.book, order, self.stats, self.trades)
        self.next_id += 1
        return f"{describe(order)} -> {outcome}"

    def cancel(self, order_id: int) -> str:
        trader = "you"
        for order, _ in self.book.resting_orders():
            if order.order_id == order_id:
                trader = order.trader
        return f"#{order_id} CANCEL -> {apply(self.book, Cancel(order_id, trader), self.stats, self.trades)}"

    def load_flow(self, seed: int, n_orders: int) -> int:
        """Queue seeded random flow. The generator numbers its orders 1..n, so shift them
        past every ID already handed out to avoid duplicate-ID rejections."""
        offset = self.next_id - 1
        for event in generate_events(seed, n_orders):
            if isinstance(event, Cancel):
                self.pending.append(Cancel(event.order_id + offset, event.trader))
            else:
                self.pending.append(replace(event, order_id=event.order_id + offset))
        self.next_id += n_orders
        return len(self.pending)

    def step(self) -> str | None:
        """Send the next queued event, or return None if nothing is queued."""
        if not self.pending:
            return None
        event = self.pending.popleft()
        return f"{describe(event)} -> {apply(self.book, event, self.stats, self.trades)}"
