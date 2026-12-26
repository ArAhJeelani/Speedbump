"""Execution costs: slippage on the fill price and commission on each trade.

Rounding rules (all money is integer cents, the same convention as the exchange):
- Fill prices are rounded *against* the trader: buys round up to the next cent,
  sells round down. Rounding can therefore never make a strategy look better.
- The percentage part of a commission rounds *up* to the next cent, for the same reason.
"""

from dataclasses import dataclass
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal

from speedbump.orders import Side

BPS = Decimal(10_000)  # basis points in 1.00 (1 bp = 0.01%)


@dataclass(frozen=True, slots=True)
class CostModel:
    fee_fixed_cents: int = 0  # charged on every fill, e.g. 100 = $1.00
    fee_bps: Decimal = Decimal(0)  # charged on traded value, e.g. 5 = 0.05%
    slippage_bps: Decimal = Decimal(0)  # buys pay this much above the open, sells get below

    def __post_init__(self) -> None:
        if type(self.fee_fixed_cents) is not int or self.fee_fixed_cents < 0:
            raise ValueError("fee_fixed_cents must be a non-negative int")
        if self.fee_bps < 0 or self.slippage_bps < 0:
            raise ValueError("fee_bps and slippage_bps must be >= 0")
        if self.slippage_bps >= BPS:
            raise ValueError("slippage_bps must be below 10000 (100%)")

    def fill_price_cents(self, side: Side, reference_price: Decimal) -> int:
        """The price actually paid or received, in whole cents."""
        if side is Side.BUY:
            raw = reference_price * 100 * (BPS + self.slippage_bps) / BPS
            return int(raw.to_integral_value(rounding=ROUND_CEILING))
        raw = reference_price * 100 * (BPS - self.slippage_bps) / BPS
        return int(raw.to_integral_value(rounding=ROUND_FLOOR))

    def fee_cents(self, notional_cents: int) -> int:
        variable = Decimal(notional_cents) * self.fee_bps / BPS
        return self.fee_fixed_cents + int(variable.to_integral_value(rounding=ROUND_CEILING))

    def max_affordable_shares(self, cash_cents: int, price_cents: int) -> int:
        """Largest whole number of shares whose cost plus fee fits in cash_cents."""
        if price_cents <= 0 or cash_cents <= self.fee_fixed_cents:
            return 0
        # Solve q * price * (1 + bps) + fixed <= cash ignoring the fee's rounding. Rounding
        # up only makes the fee larger, so q + 1 can never fit and at most a few steps
        # down are needed. This avoids counting down from cash // price one share at a time.
        budget = Decimal(cash_cents - self.fee_fixed_cents) * BPS
        exact = budget / (price_cents * (BPS + self.fee_bps))
        quantity = int(exact.to_integral_value(rounding=ROUND_FLOOR))
        while quantity > 0 and self.total_cost_cents(quantity, price_cents) > cash_cents:
            quantity -= 1
        return quantity

    def total_cost_cents(self, quantity: int, price_cents: int) -> int:
        notional = quantity * price_cents
        return notional + self.fee_cents(notional)
