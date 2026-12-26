"""`speedbump backtest DATASET --strategy ...`: run a backtest and export the results."""

import argparse
import sys
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import TextIO

from speedbump.backtest.costs import CostModel
from speedbump.backtest.experiment import load_config, run_experiment, write_experiment
from speedbump.backtest.registry import STRATEGIES, make_strategy
from speedbump.backtest.results import BacktestResult, write_results
from speedbump.backtest.runner import PARTITIONS, TestSetLocked, run_backtest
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


def parse_param(text: str) -> tuple[str, int | float | str]:
    """'short_window=20' -> ('short_window', 20). Numbers become int or float; strategies
    turn thresholds into Decimal via str(), so '-2' and '-2.0' mean the same."""
    key, sep, raw = text.partition("=")
    if not sep or not key.strip():
        raise argparse.ArgumentTypeError(f"expected key=value, got {text!r}")
    for convert in (int, float):
        try:
            return key.strip(), convert(raw)
        except ValueError:
            pass
    return key.strip(), raw


def add_backtest_command(commands: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    bt = commands.add_parser("backtest", help="run a strategy on a saved dataset")
    bt.add_argument("dataset", type=Path, help="saved dataset CSV (with its .meta.json)")
    bt.add_argument("--strategy", required=True, choices=STRATEGIES)
    bt.add_argument("--seed", type=int, help="required for --strategy random")
    bt.add_argument("--trade-probability", type=float,
                    help="random strategy: chance of trading each day (default 0.05)")
    bt.add_argument("--param", type=parse_param, action="append", default=[],
                    metavar="KEY=VALUE",
                    help="strategy parameter, repeatable, e.g. --param short_window=20")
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
        strategy = make_strategy(args.strategy, seed=args.seed,
                                 trade_probability=args.trade_probability, **dict(args.param))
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


# ---- speedbump experiment CONFIG.json ------------------------------------------------------


def add_experiment_command(
    commands: "argparse._SubParsersAction[argparse.ArgumentParser]",
) -> None:
    ex = commands.add_parser(
        "experiment", help="run every strategy in a config on every dataset, same conditions")
    ex.add_argument("config", type=Path, help="experiment JSON (see experiments/)")
    ex.add_argument("--out", type=Path, help="output directory (default results/<name>)")


def run_experiment_command(args: argparse.Namespace, out: TextIO | None = None) -> int:
    out = out or sys.stdout
    try:
        config = load_config(args.config)
        rows = run_experiment(config)
    except DatasetIntegrityError as err:
        out.write(f"INTEGRITY FAILURE: {err}\n")
        return 1
    except (ValueError, KeyError, FileNotFoundError) as err:
        sys.stderr.write(f"error: {err}\n")
        return 2
    out_dir = args.out or DEFAULT_OUT / config.name
    paths = write_experiment(config, rows, out_dir)
    if any(row.result.is_synthetic for row in rows):
        out.write(SYNTHETIC_WARNING + "\n")
    out.write(f"Experiment {config.name}: {len(config.strategies)} strategy configurations x "
              f"{len(config.datasets)} dataset(s), partition {config.partition}\n")
    out.write(f"{'symbol':<14}{'strategy':<16}{'net':>9}{'vs B&H':>9}{'maxDD':>8}"
              f"{'sharpe':>8}{'trades':>7}{'expo':>6}\n")
    for row in rows:
        r = row.result
        excess = "-" if row.excess_vs_benchmark is None else f"{row.excess_vs_benchmark:+.2%}"
        sharpe = "undef" if r.sharpe_ratio is None else f"{r.sharpe_ratio:.2f}"
        out.write(f"{r.symbol:<14}{row.label:<16}{r.net_return:>9.2%}{excess:>9}"
                  f"{r.max_drawdown:>8.2%}{sharpe:>8}{len(r.fills):>7}{r.exposure:>6.0%}\n")
    out.write(f"Wrote {len(paths)} files to {out_dir}\n")
    return 0
