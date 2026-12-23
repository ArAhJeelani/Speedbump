"""A continuous limit order book with price-time priority.

Data structures (P = number of price levels on a side, k = orders at one price level):

- Each side keeps ``levels: dict[price, deque[RestingOrder]]``. The deque is the FIFO
  queue at that price, so time priority is simply "front of the deque".
- Each side also keeps a heap of prices so the best price is found without sorting.
  Empty levels are deleted from the dict immediately but left in the heap; they are
  discarded when they reach the top ("lazy deletion"). This avoids searching the heap.
- ``OrderBook._resting`` maps order_id -> RestingOrder so cancel can find an order
  without scanning the book.

Costs:
- best price:  O(1) when the top heap entry is live. Each stale entry is popped at most
  once (O(log P)), so that cost is paid for by the push that created it.
- submit:      O(log P) to open a new price level, O(1) to join an existing one,
  plus O(1) per resting order it trades against.
- cancel:      O(1) to find the order, O(k) to remove it from its deque.
  We accept O(k) because queues at one price are short in this simulator and it keeps
  the code simple. See docs/LEARN.md for the faster alternative.

The engine never reads the clock or uses randomness: arrival order is the call order.
"""

import heapq
from collections import deque
from dataclasses import dataclass, field

from speedbump.orders import Order, Side, Trade


class OrderRejected(ValueError):
    """Raised when an order is invalid. A rejected order leaves the book unchanged."""


@dataclass(eq=False, slots=True)
class RestingOrder:
    # eq=False: deque.remove must find *this* object, never an equal-looking twin.
    order: Order
    remaining: int


@dataclass(frozen=True, slots=True)
class SubmitResult:
    trades: list[Trade]
    filled: int
    rested: int  # quantity now waiting in the book (limit orders only)
    cancelled: int  # quantity dropped (unfilled market order quantity)


@dataclass(slots=True)
class _BookSide:
    side: Side
    levels: dict[int, deque[RestingOrder]] = field(default_factory=dict)
    # heapq is a min-heap; bids are stored negated so heap[0] is always the best price.
    _heap: list[int] = field(default_factory=list)

    def _to_key(self, price: int) -> int:
        return -price if self.side is Side.BUY else price

    def best_price(self) -> int | None:
        while self._heap:
            price = self._to_key(self._heap[0])  # negation is its own inverse
            if price in self.levels:
                return price
            heapq.heappop(self._heap)
        return None

    def add(self, resting: RestingOrder) -> None:
        price = resting.order.price
        assert price is not None  # only limit orders rest
        if price not in self.levels:
            self.levels[price] = deque()
            heapq.heappush(self._heap, self._to_key(price))
        self.levels[price].append(resting)

    def remove(self, resting: RestingOrder) -> None:
        price = resting.order.price
        assert price is not None
        level = self.levels[price]
        level.remove(resting)
        if not level:
            del self.levels[price]

    def pop_front(self, price: int) -> None:
        level = self.levels[price]
        level.popleft()
        if not level:
            del self.levels[price]

    def depth(self, n: int) -> list[tuple[int, int]]:
        """Top n levels as (price, total quantity), best first."""
        pick = heapq.nlargest if self.side is Side.BUY else heapq.nsmallest
        return [(p, sum(r.remaining for r in self.levels[p])) for p in pick(n, self.levels)]


class OrderBook:
    def __init__(self) -> None:
        self._bids = _BookSide(Side.BUY)
        self._asks = _BookSide(Side.SELL)
        self._resting: dict[int, RestingOrder] = {}
        # Every accepted ID, including filled and cancelled ones, so IDs are never reused.
        self._seen_ids: set[int] = set()

    # ---- queries -------------------------------------------------------------------

    def best_bid(self) -> int | None:
        return self._bids.best_price()

    def best_ask(self) -> int | None:
        return self._asks.best_price()

    def spread(self) -> int | None:
        bid, ask = self.best_bid(), self.best_ask()
        if bid is None or ask is None:
            return None
        return ask - bid

    def depth(self, side: Side, n: int = 5) -> list[tuple[int, int]]:
        return self._side(side).depth(n)

    def resting_quantity(self, order_id: int) -> int:
        resting = self._resting.get(order_id)
        return 0 if resting is None else resting.remaining

    def resting_orders(self) -> list[tuple[Order, int]]:
        """All resting orders with their remaining quantity (for tests and invariants)."""
        return [(r.order, r.remaining) for r in self._resting.values()]

    # ---- commands ------------------------------------------------------------------

    def submit(self, order: Order) -> SubmitResult:
        self._validate(order)
        self._seen_ids.add(order.order_id)

        opposite = self._asks if order.side is Side.BUY else self._bids
        remaining = order.quantity
        trades: list[Trade] = []

        while remaining > 0:
            best = opposite.best_price()
            if best is None or not _crosses(order, best):
                break
            maker = opposite.levels[best][0]
            qty = min(remaining, maker.remaining)
            # The resting order set its price first, so the trade happens at that price.
            trades.append(_make_trade(order, maker.order, best, qty))
            remaining -= qty
            maker.remaining -= qty
            if maker.remaining == 0:
                opposite.pop_front(best)
                del self._resting[maker.order.order_id]

        filled = order.quantity - remaining
        if remaining > 0 and not order.is_market:
            resting = RestingOrder(order, remaining)
            self._side(order.side).add(resting)
            self._resting[order.order_id] = resting
            return SubmitResult(trades, filled, rested=remaining, cancelled=0)
        # A market order has no price to wait at, so whatever did not fill is dropped.
        return SubmitResult(trades, filled, rested=0, cancelled=remaining)

    def cancel(self, order_id: int) -> int:
        """Cancel a resting order. Returns the quantity cancelled, or 0 if the order is
        not resting (unknown, already filled, or already cancelled). Real exchanges see
        cancels that lose the race against a fill all the time, so this is not an error.
        """
        resting = self._resting.pop(order_id, None)
        if resting is None:
            return 0
        self._side(resting.order.side).remove(resting)
        return resting.remaining

    # ---- helpers -------------------------------------------------------------------

    def _side(self, side: Side) -> _BookSide:
        return self._bids if side is Side.BUY else self._asks

    def _validate(self, order: Order) -> None:
        # type(x) is int rejects bools (True is an int subclass) and floats.
        if type(order.order_id) is not int:
            raise OrderRejected(f"order_id must be an int, got {order.order_id!r}")
        if order.order_id in self._seen_ids:
            raise OrderRejected(f"duplicate order_id {order.order_id}")
        if not isinstance(order.side, Side):
            raise OrderRejected(f"invalid side {order.side!r}")
        if type(order.quantity) is not int or order.quantity <= 0:
            raise OrderRejected(f"quantity must be a positive int, got {order.quantity!r}")
        if order.price is not None and (type(order.price) is not int or order.price <= 0):
            raise OrderRejected(f"price must be a positive int of cents, got {order.price!r}")


def _crosses(order: Order, best_opposite: int) -> bool:
    if order.price is None:
        return True
    if order.side is Side.BUY:
        return best_opposite <= order.price
    return best_opposite >= order.price


def _make_trade(taker: Order, maker: Order, price: int, qty: int) -> Trade:
    buy, sell = (taker, maker) if taker.side is Side.BUY else (maker, taker)
    return Trade(
        price=price,
        quantity=qty,
        buy_order_id=buy.order_id,
        sell_order_id=sell.order_id,
        buyer=buy.trader,
        seller=sell.trader,
        taker_side=taker.side,
    )
