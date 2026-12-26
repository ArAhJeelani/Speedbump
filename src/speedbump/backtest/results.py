"""Turn an engine run into a research result, and export it as JSON and CSV.

The outputs contain no timestamps or machine details, so the same dataset, strategy,
seed, and costs always produce byte-identical files.
"""

import csv
import json
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

from speedbump.backtest.costs import CostModel
from speedbump.backtest.engine import EngineRun, EquityPoint, PendingOrder, RejectedOrder
from speedbump.backtest.portfolio import Fill
from speedbump.backtest.strategy import ParamValue
from speedbump.orders import format_cents

RESULT_VERSION = 1
RATIO_PLACES = Decimal("0.00000001")  # returns and drawdown are stored to 8 decimals


@dataclass(frozen=True, slots=True)
class BacktestResult:
    strategy: str
    parameters: dict[str, ParamValue]
    symbol: str
    dataset_checksum: str
    is_synthetic: bool
    partition: str
    costs: CostModel
    initial_cash_cents: int
    final_equity_cents: int
    final_cash_cents: int
    final_shares: int
    realized_pnl_cents: int
    unrealized_pnl_cents: int
    total_fees_cents: int
    total_slippage_cents: Decimal
    net_return: Decimal
    gross_return: Decimal
    max_drawdown: Decimal
    equity_curve: tuple[EquityPoint, ...]
    fills: tuple[Fill, ...]
    rejected: tuple[RejectedOrder, ...]
    unexecuted: tuple[PendingOrder, ...]

    @property
    def seed(self) -> ParamValue:
        return self.parameters.get("seed")

    @property
    def observations(self) -> int:
        return len(self.equity_curve)


def max_drawdown(curve: tuple[EquityPoint, ...]) -> Decimal:
    """Largest fall from a running peak, as a fraction of that peak. One O(n) pass."""
    peak = curve[0].equity_cents
    worst = Decimal(0)
    for point in curve:
        peak = max(peak, point.equity_cents)
        if peak > 0:
            worst = max(worst, Decimal(peak - point.equity_cents) / peak)
    return worst


def summarize(run: EngineRun, strategy: str, parameters: dict[str, ParamValue], symbol: str,
              dataset_checksum: str, is_synthetic: bool, partition: str,
              costs: CostModel) -> BacktestResult:
    p = run.portfolio
    final_close = Decimal(run.final_close)
    initial = Decimal(p.initial_cash_cents)
    final = p.equity_cents(final_close)
    # Gross return adds the costs back. It is an approximation: without costs the
    # strategy might also have bought a slightly different number of shares.
    gross_final = final + p.fees_cents + p.slippage_cents
    return BacktestResult(
        strategy=strategy,
        parameters=parameters,
        symbol=symbol,
        dataset_checksum=dataset_checksum,
        is_synthetic=is_synthetic,
        partition=partition,
        costs=costs,
        initial_cash_cents=p.initial_cash_cents,
        final_equity_cents=final,
        final_cash_cents=p.cash_cents,
        final_shares=p.shares,
        realized_pnl_cents=p.realized_pnl_cents,
        unrealized_pnl_cents=p.unrealized_pnl_cents(final_close),
        total_fees_cents=p.fees_cents,
        total_slippage_cents=p.slippage_cents,
        net_return=((final - initial) / initial).quantize(RATIO_PLACES),
        gross_return=((gross_final - initial) / initial).quantize(RATIO_PLACES),
        max_drawdown=max_drawdown(run.equity_curve).quantize(RATIO_PLACES),
        equity_curve=run.equity_curve,
        fills=run.fills,
        rejected=run.rejected,
        unexecuted=run.unexecuted,
    )


# ---- export ----------------------------------------------------------------------------


def to_json_dict(r: BacktestResult) -> dict[str, Any]:
    """Money as dollar strings like "10000.00", so no reader turns it into a float."""
    return {
        "result_version": RESULT_VERSION,
        "strategy": r.strategy,
        "parameters": r.parameters,
        "seed": r.seed,
        "dataset": {"symbol": r.symbol, "checksum_sha256": r.dataset_checksum,
                    "is_synthetic": r.is_synthetic, "partition": r.partition,
                    "start": r.equity_curve[0].date.isoformat(),
                    "end": r.equity_curve[-1].date.isoformat(),
                    "observations": r.observations},
        "costs": {"fee_fixed": money(r.costs.fee_fixed_cents),
                  "fee_bps": str(r.costs.fee_bps), "slippage_bps": str(r.costs.slippage_bps),
                  "execution": "signal at close of day t, fill at open of day t+1"},
        "summary": {
            "starting_value": money(r.initial_cash_cents),
            "ending_value": money(r.final_equity_cents),
            "ending_cash": money(r.final_cash_cents),
            "ending_shares": r.final_shares,
            "net_return": str(r.net_return),
            "gross_return": str(r.gross_return),
            "realized_pnl": money(r.realized_pnl_cents),
            "unrealized_pnl": money(r.unrealized_pnl_cents),
            "total_fees": money(r.total_fees_cents),
            "total_slippage": _cents_text(r.total_slippage_cents),
            "max_drawdown": str(r.max_drawdown),
            "trades": len(r.fills),
            "rejected_orders": len(r.rejected),
            "unexecuted_orders": len(r.unexecuted),
        },
        "rejected_orders": [
            {"signal_date": o.signal_date.isoformat(),
             "execution_date": o.execution_date.isoformat(),
             "side": o.request.side.value, "quantity": o.request.quantity, "reason": o.reason}
            for o in r.rejected
        ],
        "unexecuted_orders": [
            {"signal_date": o.signal_date.isoformat(), "side": o.request.side.value,
             "quantity": o.request.quantity,
             "reason": "signal on the final bar: no later open to execute at"}
            for o in r.unexecuted
        ],
    }


def _cents_text(cents: Decimal) -> str:
    return str((cents / 100).quantize(Decimal("0.0001")))


EQUITY_HEADER = ["date", "close", "cash", "shares", "equity"]
TRADES_HEADER = ["date", "side", "quantity", "price", "reference_open", "fee", "slippage",
                 "realized_pnl", "cash_after", "shares_after"]


def write_results(result: BacktestResult, directory: Path, name: str) -> list[Path]:
    """Write <name>.json, <name>_equity.csv, and <name>_trades.csv. Returns the paths."""
    directory.mkdir(parents=True, exist_ok=True)
    json_path = directory / f"{name}.json"
    equity_path = directory / f"{name}_equity.csv"
    trades_path = directory / f"{name}_trades.csv"

    json_path.write_text(json.dumps(to_json_dict(result), indent=2, sort_keys=True) + "\n",
                         encoding="utf-8", newline="\n")
    with equity_path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(EQUITY_HEADER)
        for e in result.equity_curve:
            writer.writerow([e.date.isoformat(), e.close, money(e.cash_cents),
                             e.shares, money(e.equity_cents)])
    with trades_path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(TRADES_HEADER)
        for t in result.fills:
            writer.writerow([t.date.isoformat(), t.side.value, t.quantity,
                             money(t.price_cents), str(t.reference_price),
                             money(t.fee_cents), _cents_text(t.slippage_cents),
                             money(t.realized_pnl_cents), money(t.cash_after_cents),
                             t.shares_after])
    return [json_path, equity_path, trades_path]


def money(cents: int) -> str:
    """Integer cents as plain dollars: 123456 -> '1234.56', -5 -> '-0.05'.
    No '$' sign, so spreadsheets and JSON readers can parse it."""
    return format_cents(cents).replace("$", "")
