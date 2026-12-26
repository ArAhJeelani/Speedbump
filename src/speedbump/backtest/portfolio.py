"""Cash, position, and P&L accounting for one asset, long only, no leverage.

All money is integer cents, so additions and subtractions are exact. The accounting
identity below holds after every transaction and is checked by property tests:

    equity = initial cash + realized P&L + unrealized P&L

where cost basis includes buy fees, so realized P&L is net of every fee paid.
"""

import datetime as dt
from dataclasses import dataclass
from decimal import ROUND_HALF_EVEN, Decimal

from speedbump.orders import Side


class TradeRejected(ValueError):
    """The portfolio refused a transaction; its state is unchanged."""


@dataclass(frozen=True, slots=True)
class Fill:
    """One executed trade, as it appears in the trade history."""

    date: dt.date
    side: Side
    quantity: int
    price_cents: int  # actual fill price after slippage
    reference_price: Decimal  # the open price the fill was modelled from
    fee_cents: int
    slippage_cents: Decimal  # cost of slippage versus the reference price (>= 0)
    realized_pnl_cents: int  # 0 for buys
    cash_after_cents: int
    shares_after: int


class Portfolio:
    def __init__(self, initial_cash_cents: int) -> None:
        if type(initial_cash_cents) is not int or initial_cash_cents <= 0:
            raise ValueError("initial cash must be a positive int of cents")
        self.initial_cash_cents = initial_cash_cents
        self.cash_cents = initial_cash_cents
        self.shares = 0
        # What the shares currently held cost, including buy fees.
        self.cost_basis_cents = 0
        self.realized_pnl_cents = 0
        self.fees_cents = 0
        self.slippage_cents = Decimal(0)
        self.fills: list[Fill] = []

    @property
    def average_cost_cents(self) -> Decimal | None:
        """Average cost per share held (fees included), or None when flat."""
        if self.shares == 0:
            return None
        return Decimal(self.cost_basis_cents) / self.shares

    def buy(self, date: dt.date, quantity: int, price_cents: int, fee_cents: int,
            reference_price: Decimal) -> Fill:
        _check_trade(quantity, price_cents, fee_cents)
        cost = quantity * price_cents + fee_cents
        if cost > self.cash_cents:
            raise TradeRejected(
                f"insufficient cash: need {cost} cents, have {self.cash_cents}"
            )
        self.cash_cents -= cost
        self.shares += quantity
        self.cost_basis_cents += cost
        return self._record(date, Side.BUY, quantity, price_cents, fee_cents, reference_price,
                            realized=0)

    def sell(self, date: dt.date, quantity: int, price_cents: int, fee_cents: int,
             reference_price: Decimal) -> Fill:
        _check_trade(quantity, price_cents, fee_cents)
        if quantity > self.shares:
            raise TradeRejected(f"insufficient shares: selling {quantity}, hold {self.shares}")
        proceeds = quantity * price_cents - fee_cents
        if self.cash_cents + proceeds < 0:
            # Only possible if the fee exceeds the sale value and cash cannot cover it.
            raise TradeRejected("insufficient cash to pay the fee on this sale")
        if quantity == self.shares:
            basis_removed = self.cost_basis_cents  # selling out leaves no rounding residue
        else:
            share = Decimal(self.cost_basis_cents) * quantity / self.shares
            basis_removed = int(share.to_integral_value(rounding=ROUND_HALF_EVEN))
        realized = proceeds - basis_removed
        self.cash_cents += proceeds
        self.shares -= quantity
        self.cost_basis_cents -= basis_removed
        self.realized_pnl_cents += realized
        return self._record(date, Side.SELL, quantity, price_cents, fee_cents, reference_price,
                            realized=realized)

    def market_value_cents(self, price: Decimal) -> int:
        # Valuation only: adjusted closes can have sub-cent digits, so round to the nearest
        # cent (half-even). Cash is never affected by this rounding.
        value = self.shares * price * 100
        return int(value.to_integral_value(rounding=ROUND_HALF_EVEN))

    def equity_cents(self, price: Decimal) -> int:
        return self.cash_cents + self.market_value_cents(price)

    def unrealized_pnl_cents(self, price: Decimal) -> int:
        return self.market_value_cents(price) - self.cost_basis_cents

    def _record(self, date: dt.date, side: Side, quantity: int, price_cents: int,
                fee_cents: int, reference_price: Decimal, realized: int) -> Fill:
        # Positive when the fill was worse than the open: buys above it, sells below it.
        gap = price_cents - reference_price * 100
        slippage = (gap if side is Side.BUY else -gap) * quantity
        self.fees_cents += fee_cents
        self.slippage_cents += slippage
        fill = Fill(date, side, quantity, price_cents, reference_price, fee_cents, slippage,
                    realized, self.cash_cents, self.shares)
        self.fills.append(fill)
        return fill


def _check_trade(quantity: int, price_cents: int, fee_cents: int) -> None:
    if type(quantity) is not int or quantity <= 0:
        raise TradeRejected(f"quantity must be a positive int, got {quantity!r}")
    if type(price_cents) is not int or price_cents < 0:
        raise TradeRejected(f"price must be a non-negative int of cents, got {price_cents!r}")
    if type(fee_cents) is not int or fee_cents < 0:
        raise TradeRejected(f"fee must be a non-negative int of cents, got {fee_cents!r}")
