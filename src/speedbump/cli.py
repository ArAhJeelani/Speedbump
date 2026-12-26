"""Command line entry point: `python -m speedbump <command> ...` or `speedbump <command>`."""

import argparse
import sys
from collections.abc import Sequence

from speedbump.backtest.cli import (
    add_backtest_command,
    add_experiment_command,
    run_backtest_command,
    run_experiment_command,
)
from speedbump.data.cli import add_data_commands, run_data_command
from speedbump.demo import run_demo


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="speedbump", description="SpeedBump quantitative trading research platform"
    )
    commands = parser.add_subparsers(dest="command", required=True)
    add_data_commands(commands)
    add_backtest_command(commands)
    add_experiment_command(commands)

    demo = commands.add_parser("demo", help="replay seeded random orders through the book")
    demo.add_argument("--seed", type=int, default=42, help="random seed (default 42)")
    demo.add_argument("--orders", type=int, default=200, help="new orders to send (default 200)")
    demo.add_argument(
        "--delay", type=float, default=0.0, help="seconds to pause between events (default 0)"
    )

    commands.add_parser("gui", help="open the desktop interface")

    args = parser.parse_args(argv)
    if args.command == "data":
        return run_data_command(args)
    if args.command == "backtest":
        return run_backtest_command(args)
    if args.command == "experiment":
        return run_experiment_command(args)
    if args.command == "gui":
        # Imported here so the terminal demo still works where tkinter is missing.
        from speedbump.gui import run_gui

        run_gui()
        return 0
    if args.orders < 0:
        parser.error("--orders must be >= 0")
    if args.delay < 0:
        parser.error("--delay must be >= 0")
    run_demo(args.seed, args.orders, args.delay, sys.stdout)
    return 0
