"""Transaction costs and portfolio accounting."""

import datetime as dt
from decimal import Decimal

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from speedbump.backtest.costs import CostModel
from speedbump.backtest.portfolio import Portfolio, TradeRejected
from speedbump.orders import Side

DAY = dt.date(2024, 1, 2)
P50 = Decimal(50)


# ---- costs -----------------------------------------------------------------------------


def test_slippage_rounds_against_the_trader() -> None:
    costs = CostModel(slippage_bps=Decimal(5))
    # 79.61 * 1.0005 = 79.649805 -> buyer pays 79.65; 79.61 * 0.9995 = 79.570195 -> 79.57
    assert costs.fill_price_cents(Side.BUY, Decimal("79.61")) == 7965
    assert costs.fill_price_cents(Side.SELL, Decimal("79.61")) == 7957


def test_zero_slippage_rounds_sub_cent_opens_against_the_trader() -> None:
    costs = CostModel()
    assert costs.fill_price_cents(Side.BUY, Decimal("27.3456")) == 2735
    assert costs.fill_price_cents(Side.SELL, Decimal("27.3456")) == 2734
    assert costs.fill_price_cents(Side.BUY, Decimal("50")) == 5000


def test_fee_is_fixed_plus_bps_rounded_up() -> None:
    costs = CostModel(fee_fixed_cents=100, fee_bps=Decimal(1))
    assert costs.fee_cents(995_625) == 100 + 100  # 99.5625 cents rounds up to 100
    assert costs.fee_cents(1_000_000) == 100 + 100  # exactly 100 cents
    assert costs.fee_cents(0) == 100
    assert CostModel().fee_cents(123_456) == 0


@pytest.mark.parametrize(
    "kwargs",
    [{"fee_fixed_cents": -1}, {"fee_bps": Decimal(-1)}, {"slippage_bps": Decimal(-1)},
     {"slippage_bps": Decimal(10_000)}, {"fee_fixed_cents": 1.5}],
)
def test_invalid_cost_models_are_rejected(kwargs: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        CostModel(**kwargs)  # type: ignore[arg-type]


@given(st.integers(1, 10**9), st.integers(1, 10**6), st.integers(0, 2_000),
       st.integers(0, 500))
def test_max_affordable_is_exactly_the_largest_fitting_quantity(
    cash: int, price: int, fixed: int, bps: int
) -> None:
    costs = CostModel(fee_fixed_cents=fixed, fee_bps=Decimal(bps))
    q = costs.max_affordable_shares(cash, price)
    assert q >= 0
    if q > 0:
        assert costs.total_cost_cents(q, price) <= cash
    assert costs.total_cost_cents(q + 1, price) > cash


# ---- portfolio -------------------------------------------------------------------------


def test_buy_then_partial_and_full_sell_by_hand() -> None:
    p = Portfolio(1_000_000)
    p.buy(DAY, 100, 5000, 100, P50)  # cost 500,000 + 100 fee
    assert (p.cash_cents, p.shares, p.cost_basis_cents) == (499_900, 100, 500_100)
    assert p.average_cost_cents == Decimal("5001")

    fill = p.sell(DAY, 40, 6000, 100, Decimal(60))  # proceeds 240,000 - 100
    # basis removed = 500,100 * 40 / 100 = 200,040; realized = 239,900 - 200,040
    assert fill.realized_pnl_cents == 39_860
    assert (p.cash_cents, p.shares, p.cost_basis_cents) == (739_800, 60, 300_060)

    p.sell(DAY, 60, 4000, 100, Decimal(40))  # proceeds 240,000 - 100 = 239,900
    assert p.realized_pnl_cents == 39_860 + (239_900 - 300_060)
    assert (p.shares, p.cost_basis_cents, p.average_cost_cents) == (0, 0, None)
    assert p.cash_cents == 979_700
    assert p.fees_cents == 300
    assert p.equity_cents(P50) == 1_000_000 + p.realized_pnl_cents


def test_insufficient_cash_and_shares_leave_state_unchanged() -> None:
    p = Portfolio(10_000)
    with pytest.raises(TradeRejected, match="insufficient cash"):
        p.buy(DAY, 2, 5000, 1, P50)  # 10,001 > 10,000
    with pytest.raises(TradeRejected, match="insufficient shares"):
        p.sell(DAY, 1, 5000, 0, P50)
    assert (p.cash_cents, p.shares, p.fills) == (10_000, 0, [])
    p.buy(DAY, 2, 5000, 0, P50)  # exactly affordable
    assert p.cash_cents == 0


@pytest.mark.parametrize(("qty", "price", "fee"), [(0, 100, 0), (-1, 100, 0), (1, -1, 0),
                                                   (1, 100, -1), (True, 100, 0), (1.5, 100, 0)])
def test_invalid_transactions_are_rejected(qty: object, price: object, fee: object) -> None:
    p = Portfolio(1_000_000)
    with pytest.raises(TradeRejected):
        p.buy(DAY, qty, price, fee, P50)  # type: ignore[arg-type]


def test_initial_cash_must_be_positive_int() -> None:
    for bad in (0, -5, 100.0):
        with pytest.raises(ValueError):
            Portfolio(bad)  # type: ignore[arg-type]


def test_zero_cost_round_trip_at_same_price_conserves_cash() -> None:
    p = Portfolio(1_000_000)
    p.buy(DAY, 123, 4321, 0, Decimal("43.21"))
    assert p.equity_cents(Decimal("43.21")) == 1_000_000
    p.sell(DAY, 123, 4321, 0, Decimal("43.21"))
    assert (p.cash_cents, p.realized_pnl_cents) == (1_000_000, 0)


def test_slippage_is_recorded_as_a_cost() -> None:
    p = Portfolio(1_000_000)
    fill = p.buy(DAY, 10, 5005, 0, P50)
    assert fill.slippage_cents == Decimal(50)
    fill = p.sell(DAY, 10, 4995, 0, P50)
    assert fill.slippage_cents == Decimal(50)
    assert p.slippage_cents == Decimal(100)


ops = st.lists(
    st.tuples(st.sampled_from(["buy", "sell"]), st.integers(1, 300),
              st.integers(1, 20_000), st.integers(0, 500)),
    max_size=60,
)


@settings(max_examples=300)
@given(st.integers(1, 5_000_000), ops, st.integers(1, 20_000))
def test_accounting_identity_and_no_money_creation(
    cash: int, operations: list[tuple[str, int, int, int]], mark: int
) -> None:
    p = Portfolio(cash)
    for kind, qty, price, fee in operations:
        before = (p.cash_cents, p.shares, p.cost_basis_cents, p.realized_pnl_cents)
        try:
            if kind == "buy":
                p.buy(DAY, qty, price, fee, Decimal(price) / 100)
            else:
                p.sell(DAY, qty, price, fee, Decimal(price) / 100)
        except TradeRejected:
            assert (p.cash_cents, p.shares, p.cost_basis_cents, p.realized_pnl_cents) == before
        mark_price = Decimal(mark) / 100
        assert p.cash_cents >= 0 and p.shares >= 0
        # equity = initial + realized + unrealized, exactly, after every step.
        assert p.equity_cents(mark_price) == (
            cash + p.realized_pnl_cents + p.unrealized_pnl_cents(mark_price)
        )
        # Money only leaves through fees and price changes: valued at each fill's own
        # price, total wealth can only have gone down by the fees paid.
    traded_value = sum(f.quantity * f.price_cents * (1 if f.side is Side.SELL else -1)
                       for f in p.fills)
    assert p.cash_cents == cash + traded_value - p.fees_cents
