"""Plain data types shared by the engine, the generator, and the demo."""

from dataclasses import dataclass
from enum import Enum


class Side(Enum):
    BUY = "buy"
    SELL = "sell"


@dataclass(frozen=True, slots=True)
class Order:
    """An instruction to buy or sell.

    Prices are integer cents so that arithmetic is exact: 0.1 + 0.2 != 0.3 in floats,
    and an exchange cannot afford rounding surprises.
    A price of None means a market order: trade at any price, never rest in the book.
    """

    order_id: int
    trader: str
    side: Side
    quantity: int
    price: int | None = None

    @property
    def is_market(self) -> bool:
        return self.price is None


@dataclass(frozen=True, slots=True)
class Trade:
    """One execution between an incoming (taker) order and a resting (maker) order."""

    price: int
    quantity: int
    buy_order_id: int
    sell_order_id: int
    buyer: str
    seller: str
    taker_side: Side


def format_cents(cents: int) -> str:
    """Render integer cents as dollars, e.g. 10001 -> '$100.01'."""
    sign = "-" if cents < 0 else ""
    dollars, rest = divmod(abs(cents), 100)
    return f"{sign}${dollars}.{rest:02d}"
