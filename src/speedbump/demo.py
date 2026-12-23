"""Terminal demo: replay seeded order flow through the book and show what happens."""

import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from typing import TextIO

from speedbump.book import OrderBook
from speedbump.generator import Cancel, Event, generate_events
from speedbump.orders import Order, Side, Trade, format_cents

CLEAR_SCREEN = "\033[2J\033[H"
LEVELS = 5
RECENT_TRADES = 5


@dataclass(slots=True)
class Stats:
    limit_orders: int = 0
    market_orders: int = 0
    cancel_requests: int = 0
    cancels_done: int = 0
    trades: int = 0
    volume: int = 0


def describe(event: Event) -> str:
    if isinstance(event, Cancel):
        return f"#{event.order_id} CANCEL ({event.trader})"
    price = "MARKET" if event.price is None else f"LIMIT @ {format_cents(event.price)}"
    return f"#{event.order_id} {event.side.value.upper()} {event.quantity} {price} ({event.trader})"


def render_book(book: OrderBook, recent: deque[Trade]) -> list[str]:
    bids, asks = book.depth(Side.BUY, LEVELS), book.depth(Side.SELL, LEVELS)
    lines = [
        f"{'BIDS':^21}   {'ASKS':^21}".rstrip(),
        f"{'qty':>8} {'price':>12}   price        qty",
    ]
    for i in range(LEVELS):
        bid = f"{bids[i][1]:>8} {format_cents(bids[i][0]):>12}" if i < len(bids) else " " * 21
        ask = f"{format_cents(asks[i][0]):<12} {asks[i][1]:<8}" if i < len(asks) else ""
        lines.append(f"{bid}   {ask}".rstrip())
    lines.append(f"Spread: {spread_text(book)}")
    lines.append("Recent trades (newest first):")
    if not recent:
        lines.append("  (none yet)")
    for t in reversed(recent):
        price = format_cents(t.price)
        lines.append(f"  {t.quantity:>4} @ {price}  buyer {t.buyer}  seller {t.seller}")
    return lines


def spread_text(book: OrderBook) -> str:
    bid, ask, spread = book.best_bid(), book.best_ask(), book.spread()
    if spread is None:
        return f"n/a (best bid {_maybe(bid)}, best ask {_maybe(ask)})"
    return f"{format_cents(spread)} (best bid {_maybe(bid)}, best ask {_maybe(ask)})"


def _maybe(price: int | None) -> str:
    return "none" if price is None else format_cents(price)


def run_demo(
    seed: int,
    n_orders: int,
    delay: float,
    out: TextIO,
    sleep: Callable[[float], None] = time.sleep,
) -> Stats:
    """Run the demo. With delay > 0 the screen is redrawn after every event; otherwise
    only the final book is shown, so plain output stays short and easy to diff."""
    book = OrderBook()
    stats = Stats()
    recent: deque[Trade] = deque(maxlen=RECENT_TRADES)
    events = generate_events(seed, n_orders)
    last = "(no events)"

    for step, event in enumerate(events, start=1):
        last = f"{describe(event)} -> {apply(book, event, stats, recent)}"
        if delay > 0:
            title = f"SpeedBump demo  seed={seed}  event {step}/{len(events)}"
            frame = [title, f"Last: {last}", ""]
            out.write(CLEAR_SCREEN + "\n".join(frame + render_book(book, recent)) + "\n")
            out.flush()
            sleep(delay)

    if delay <= 0:
        out.write(f"SpeedBump demo  seed={seed}  final book after {len(events)} events\n")
        out.write(f"Last: {last}\n\n")
        out.write("\n".join(render_book(book, recent)) + "\n")

    out.write("\n" + "\n".join(summary_lines(stats, book)) + "\n")
    return stats


def apply(book: OrderBook, event: Event, stats: Stats, recent: deque[Trade]) -> str:
    """Send one event to the book, update the stats, and say what happened."""
    if isinstance(event, Cancel):
        stats.cancel_requests += 1
        cancelled = book.cancel(event.order_id)
        if cancelled:
            stats.cancels_done += 1
            return f"cancelled {cancelled}"
        return "too late: nothing resting"

    assert isinstance(event, Order)
    if event.is_market:
        stats.market_orders += 1
    else:
        stats.limit_orders += 1
    result = book.submit(event)
    stats.trades += len(result.trades)
    stats.volume += result.filled
    recent.extend(result.trades)

    parts = [f"{len(result.trades)} trade(s), filled {result.filled}"]
    if result.rested:
        parts.append(f"rested {result.rested}")
    if result.cancelled:
        parts.append(f"dropped {result.cancelled}")
    return ", ".join(parts)


def summary_lines(stats: Stats, book: OrderBook) -> list[str]:
    return [
        "Summary",
        f"  Orders:        {stats.limit_orders + stats.market_orders} "
        f"({stats.limit_orders} limit, {stats.market_orders} market)",
        f"  Cancels:       {stats.cancel_requests} requested, {stats.cancels_done} succeeded",
        f"  Trades:        {stats.trades}",
        f"  Volume:        {stats.volume} shares",
        f"  Resting:       {len(book.resting_orders())} orders",
        f"  Final spread:  {spread_text(book)}",
    ]
