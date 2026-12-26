"""`speedbump backtest DATASET --strategy ...`: run a backtest and export the results."""

import argparse
import sys
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import TextIO

from speedbump.backtest.costs import CostModel
from speedbump.backtest.results import BacktestResult, write_results
from speedbump.backtest.runner import PARTITIONS, TestSetLocked, run_backtest
from speedbump.backtest.strategy import STRATEGIES, make_strategy
from speedbump.data.storage import DatasetIntegrityError, load_dataset
from speedbump.orders import format_cents
from speedbump.session import parse_dollars

DEFAULT_OUT = Path("results")
SYNTHETIC_WARNING = ("*** SYNTHETIC DATA: these numbers test the engine; they are NOT "
                     "evidence that any strategy works in real markets ***")


def _dollars(text: str) -> int:
    try:
        return parse_dollars(text)
    except ValueError as err:
        raise argparse.ArgumentTypeError(str(err)) from None


def _bps(text: str) -> Decimal:
    try:
        value = Decimal(text)
    except InvalidOperation:
        raise argparse.ArgumentTypeError(f"not a number: {text!r}") from None
    if not value.is_finite() or value < 0:
        raise argparse.ArgumentTypeError(f"must be a non-negative number, got {text!r}")
    return value


def add_backtest_command(commands: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    bt = commands.add_parser("backtest", help="run a strategy on a saved dataset")
    bt.add_argument("dataset", type=Path, help="saved dataset CSV (with its .meta.json)")
    bt.add_argument("--strategy", required=True, choices=STRATEGIES)
    bt.add_argument("--seed", type=int, help="required for --strategy random")
    bt.add_argument("--trade-probability", type=float, default=0.05,
                    help="random strategy: chance of trading each day (default 0.05)")
    bt.add_argument("--capital", type=_dollars, default=parse_dollars("10000"),
                    help="starting cash in dollars (default 10000)")
    bt.add_argument("--fee", type=_dollars, default=0, help="fixed fee per trade, dollars")
    bt.add_argument("--fee-bps", type=_bps, default=Decimal(0),
                    help="fee as basis points of trade value (1 bp = 0.01%%)")
    bt.add_argument("--slippage-bps", type=_bps, default=Decimal(0),
                    help="slippage versus the open, basis points")
    bt.add_argument("--partition", choices=PARTITIONS, default="validation")
    bt.add_argument("--use-test-set", action="store_true",
                    help="unlock the held-out test partition (final evaluation only)")
    bt.add_argument("--out", type=Path, default=DEFAULT_OUT, help="results directory")


def run_backtest_command(args: argparse.Namespace, out: TextIO | None = None) -> int:
    out = out or sys.stdout
    try:
        if args.capital <= 0:
            raise ValueError("--capital must be positive")
        costs = CostModel(args.fee, args.fee_bps, args.slippage_bps)
        strategy = make_strategy(args.strategy, args.seed, args.trade_probability)
        dataset = load_dataset(args.dataset)
        result = run_backtest(dataset, strategy, args.capital, costs, args.partition,
                              args.use_test_set)
    except DatasetIntegrityError as err:
        out.write(f"INTEGRITY FAILURE: {err}\n")
        return 1
    except (ValueError, FileNotFoundError) as err:  # TestSetLocked is a ValueError
        prefix = "LOCKED" if isinstance(err, TestSetLocked) else "error"
        sys.stderr.write(f"{prefix}: {err}\n")
        return 2

    seed = f"_seed{result.seed}" if result.seed is not None else ""
    name = f"{result.symbol}_{result.strategy}_{result.partition}{seed}"
    paths = write_results(result, args.out, name)
    _print_summary(result, out)
    out.write("Wrote " + ", ".join(str(p) for p in paths) + "\n")
    return 0


def _print_summary(r: BacktestResult, out: TextIO) -> None:
    if r.is_synthetic:
        out.write(SYNTHETIC_WARNING + "\n")
    first, last = r.equity_curve[0].date, r.equity_curve[-1].date
    lines = [
        f"Strategy:        {r.strategy} {r.parameters or ''}".rstrip(),
        f"Data:            {r.symbol} [{r.partition}] {first} to {last}, "
        f"{r.observations} bars, checksum {r.dataset_checksum[:12]}...",
        f"Costs:           fee {format_cents(r.costs.fee_fixed_cents)} + {r.costs.fee_bps} bps, "
        f"slippage {r.costs.slippage_bps} bps",
        f"Start -> end:    {format_cents(r.initial_cash_cents)} -> "
        f"{format_cents(r.final_equity_cents)}",
        f"Net return:      {r.net_return * 100:.2f}%   (gross, costs added back: "
        f"{r.gross_return * 100:.2f}%)",
        f"Max drawdown:    {r.max_drawdown * 100:.2f}%",
        f"Trades:          {len(r.fills)}   fees {format_cents(r.total_fees_cents)}   "
        f"slippage ${r.total_slippage_cents / 100:.2f}",
        f"P&L:             realized {format_cents(r.realized_pnl_cents)}   "
        f"unrealized {format_cents(r.unrealized_pnl_cents)}",
        f"Final position:  {r.final_shares} shares, {format_cents(r.final_cash_cents)} cash",
    ]
    if r.rejected:
        lines.append(f"Rejected orders: {len(r.rejected)} (see JSON for reasons)")
    if r.unexecuted:
        lines.append(f"Unexecuted:      {len(r.unexecuted)} order(s) signalled on the last bar")
    out.write("\n".join(lines) + "\n")
