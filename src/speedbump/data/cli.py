"""`speedbump data ...` commands: download, import, synth, validate, verify, stats, split,
formats.

Exit codes: 0 success, 1 the data is invalid or fails an integrity check,
2 bad command-line arguments.
"""

import argparse
import datetime as dt
import sys
import time
from pathlib import Path
from typing import TextIO

from speedbump.data.importer import FORMATS, import_csv, parse_csv_text, parse_iso_date
from speedbump.data.models import (
    SYNTHETIC_PREFIX,
    MarketDataset,
    PriceAdjustment,
    ValidationResult,
)
from speedbump.data.partition import chronological_split
from speedbump.data.stats import compute_stats
from speedbump.data.storage import DatasetIntegrityError, load_dataset, save_dataset
from speedbump.data.synthetic import generate_synthetic
from speedbump.data.twelvedata import ADJUSTMENTS, ProviderError, api_key, download, load_universe

DEFAULT_OUT = Path("data") / "processed"
MAX_ISSUES_SHOWN = 25
DATA_DIR = Path("data")
# Twelve Data's free plan allows 8 requests a minute; one every 8 s stays under it.
REQUEST_PAUSE_SECONDS = 8.0
SYNTHETIC_BANNER = "*** SYNTHETIC DATA: generated for testing, NOT real market observations ***"


def _date(text: str) -> dt.date:
    try:
        return parse_iso_date(text)
    except ValueError as err:
        raise argparse.ArgumentTypeError(str(err)) from None


def add_data_commands(commands: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    data = commands.add_parser("data", help="historical market data tools")
    sub = data.add_subparsers(dest="data_command", required=True)
    adjustments = [a.value for a in PriceAdjustment]

    dl = sub.add_parser("download", help="download daily bars from Twelve Data (needs "
                        "the TWELVEDATA_API_KEY environment variable)")
    dl.add_argument("symbols", nargs="*", help="ticker symbols, e.g. SPY QQQ")
    dl.add_argument("--universe", type=Path, help="JSON universe file (symbols + dates)")
    dl.add_argument("--start", type=_date, help="first date, YYYY-MM-DD")
    dl.add_argument("--end", type=_date, help="last date, YYYY-MM-DD")
    dl.add_argument("--adjust", choices=list(ADJUSTMENTS), default="all",
                    help="price adjustment requested from the provider (default all)")
    dl.add_argument("--data-dir", type=Path, default=DATA_DIR,
                    help="raw responses go to DIR/raw, datasets to DIR/processed")

    imp = sub.add_parser("import", help="validate a CSV file and save it as a dataset")
    imp.add_argument("file", type=Path)
    imp.add_argument("--symbol", required=True)
    imp.add_argument("--format", required=True, choices=list(FORMATS))
    imp.add_argument("--source", help="data provider name (required for --format generic)")
    imp.add_argument("--adjustment", choices=adjustments,
                     help="price adjustment (required when the format does not fix it)")
    imp.add_argument("--start", type=_date, help="first date to keep, YYYY-MM-DD")
    imp.add_argument("--end", type=_date, help="last date to keep, YYYY-MM-DD")
    imp.add_argument("--retrieved-on", type=_date, help="date you downloaded the file")
    imp.add_argument("--out", type=Path, default=DEFAULT_OUT)

    syn = sub.add_parser("synth", help="generate a seeded synthetic dataset for testing")
    syn.add_argument("--symbol", default="SYN-RANDOM", help=f"must start with {SYNTHETIC_PREFIX}")
    syn.add_argument("--seed", type=int, required=True)
    syn.add_argument("--days", type=int, default=1000)
    syn.add_argument("--start", type=_date, default=dt.date(2020, 1, 1))
    syn.add_argument("--out", type=Path, default=DEFAULT_OUT)

    val = sub.add_parser("validate", help="check a raw CSV file without saving anything")
    val.add_argument("file", type=Path)
    val.add_argument("--format", required=True, choices=list(FORMATS))
    val.add_argument("--start", type=_date)
    val.add_argument("--end", type=_date)

    for name, text in (
        ("verify", "check a saved dataset against its checksum and metadata"),
        ("stats", "show provenance and summary statistics of a saved dataset"),
    ):
        sub.add_parser(name, help=text).add_argument("dataset", type=Path)

    spl = sub.add_parser("split", help="show the chronological train/validation/test split")
    spl.add_argument("dataset", type=Path)
    spl.add_argument("--train", type=int, default=60, help="train percent (default 60)")
    spl.add_argument("--validation", type=int, default=20, help="validation percent (default 20)")

    sub.add_parser("formats", help="list supported CSV formats and their conventions")


def run_data_command(args: argparse.Namespace, out: TextIO | None = None) -> int:
    # Look up sys.stdout at call time: a default argument would freeze the stream that
    # existed at import, so redirected or captured output would be lost.
    out = out or sys.stdout
    try:
        match args.data_command:
            case "download":
                return _download(args, out)
            case "import":
                return _import(args, out)
            case "synth":
                return _synth(args, out)
            case "validate":
                return _validate(args, out)
            case "verify":
                ds = load_dataset(args.dataset)  # load_dataset verifies everything
                _banner(ds, out)
                out.write(f"OK: {args.dataset} matches checksum {ds.metadata.checksum}\n")
                return 0
            case "stats":
                _print_stats(load_dataset(args.dataset), out)
                return 0
            case "split":
                return _split(args, out)
            case "formats":
                for fmt in FORMATS.values():
                    adj = fmt.adjustment.value if fmt.adjustment else "you must state it"
                    out.write(f"{fmt.name}\n  source: {fmt.source or 'you must state it'}\n"
                              f"  adjustment: {adj}\n  columns: {fmt.columns}\n  {fmt.note}\n")
                return 0
    except DatasetIntegrityError as err:
        out.write(f"INTEGRITY FAILURE: {err}\n")
        return 1
    except (ValueError, FileNotFoundError) as err:
        sys.stderr.write(f"error: {err}\n")
        return 2
    raise AssertionError(f"unhandled data command {args.data_command}")


def _download(args: argparse.Namespace, out: TextIO) -> int:
    if args.universe:
        universe = load_universe(args.universe)
        symbols, start, end, adjust = (universe.symbols, universe.start, universe.end,
                                       universe.adjust)
    else:
        if not args.symbols or args.start is None or args.end is None:
            raise ValueError("give SYMBOLS with --start and --end, or --universe FILE")
        symbols, start, end, adjust = tuple(args.symbols), args.start, args.end, args.adjust
    try:
        key = api_key()
    except ProviderError as err:
        out.write(f"BLOCKED: {err}\n")
        return 1
    failures = 0
    for i, symbol in enumerate(symbols):
        if i:
            time.sleep(REQUEST_PAUSE_SECONDS)
        try:
            # The wall clock is read here only to record when the data was downloaded.
            report = download(symbol, start, end, args.data_dir, adjust=adjust, key=key,
                              retrieved_at=dt.datetime.now(dt.UTC))
        except ProviderError as err:
            out.write(f"FAILED {symbol}: {err}\n")
            failures += 1
            continue
        m = report.dataset.metadata
        out.write(f"Saved {m.record_count} bars of {m.symbol} ({m.start} to {m.end}, "
                  f"{m.adjustment.value}) to {report.path}\n"
                  f"  checksum {m.checksum}\n  retrieved {m.retrieved_on}; weekdays "
                  f"without a bar (holidays or missing): {report.missing_weekdays}\n")
        for warning in report.warnings:
            out.write(f"  warning: {warning}\n")
    return 1 if failures else 0


def _import(args: argparse.Namespace, out: TextIO) -> int:
    report = import_csv(
        args.file, args.format, args.symbol,
        source=args.source,
        adjustment=PriceAdjustment(args.adjustment) if args.adjustment else None,
        start=args.start, end=args.end, retrieved_on=args.retrieved_on,
    )
    _print_validation(report.validation, out)
    if report.dataset is None:
        out.write("Import refused: fix the errors above. Nothing was saved.\n")
        return 1
    path = save_dataset(report.dataset, args.out)
    m = report.dataset.metadata
    out.write(f"Saved {m.record_count} bars of {m.symbol} ({m.start} to {m.end}) to {path}\n"
              f"Checksum: {m.checksum}\n")
    return 0


def _synth(args: argparse.Namespace, out: TextIO) -> int:
    symbol = args.symbol.strip().upper()
    ds = generate_synthetic(seed=args.seed, days=args.days, symbol=symbol, start=args.start)
    path = save_dataset(ds, args.out)
    _banner(ds, out)
    out.write(f"Saved {ds.metadata.record_count} synthetic bars to {path}\n"
              f"Checksum: {ds.metadata.checksum}\n")
    return 0


def _validate(args: argparse.Namespace, out: TextIO) -> int:
    try:
        text = args.file.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as err:
        out.write(f"INVALID: file is not UTF-8 text: {err}\n")
        return 1
    _, result = parse_csv_text(text, FORMATS[args.format], args.start, args.end)
    _print_validation(result, out)
    return 0 if result.is_valid else 1


def _split(args: argparse.Namespace, out: TextIO) -> int:
    ds = load_dataset(args.dataset)
    split = chronological_split(ds, args.train, args.validation)
    _banner(ds, out)
    out.write(f"{ds.metadata.symbol}: {len(ds.bars)} bars, dataset checksum "
              f"{split.dataset_checksum[:16]}...\n")
    out.write(f"{'partition':<12}{'bars':>6}  {'share':>6}  {'start':<12}end\n")
    for p in split.partitions():
        share = f"{100 * len(p) / len(ds.bars):.1f}%"
        out.write(f"{p.name:<12}{len(p):>6}  {share:>6}  {p.start!s:<12}{p.end}\n")
    out.write("Partitions are contiguous, in time order, and share no dates.\n")
    return 0


def _print_validation(result: ValidationResult, out: TextIO) -> None:
    status = "VALID" if result.is_valid else "INVALID"
    out.write(f"{status}: {result.rows_read} rows read, "
              f"{result.rows_in_range} valid in date range, "
              f"{len(result.errors)} error(s), {len(result.warnings)} warning(s)\n")
    for label, issues in (("error", result.errors), ("warning", result.warnings)):
        for issue in issues[:MAX_ISSUES_SHOWN]:
            out.write(f"  {label}: {issue}\n")
        if len(issues) > MAX_ISSUES_SHOWN:
            out.write(f"  ... and {len(issues) - MAX_ISSUES_SHOWN} more {label}(s)\n")


def _banner(ds: MarketDataset, out: TextIO) -> None:
    if ds.metadata.is_synthetic:
        out.write(SYNTHETIC_BANNER + "\n")


def _print_stats(ds: MarketDataset, out: TextIO) -> None:
    m, s = ds.metadata, compute_stats(ds)
    _banner(ds, out)
    stdev = "n/a" if s.daily_return_stdev_pct is None else f"{s.daily_return_stdev_pct:.3f}%"
    lines = [
        f"Symbol:          {m.symbol}",
        f"Source:          {m.source} ({m.source_detail})",
        f"Synthetic:       {'YES' if m.is_synthetic else 'no'}",
        f"Adjustment:      {m.adjustment.value}",
        f"Retrieved on:    {m.retrieved_on or 'not recorded'}",
        f"Records:         {s.records}",
        f"Date range:      {s.first_date} to {s.last_date}",
        f"Close:           first {s.first_close}, last {s.last_close}",
        f"Close range:     min {s.min_close} on {s.min_close_date}, "
        f"max {s.max_close} on {s.max_close_date}",
        f"Total return:    {s.total_return_pct:.2f}%",
        f"Daily return sd: {stdev}",
        f"Mean volume:     {s.mean_volume:.0f}",
        f"Zero-volume days:{s.zero_volume_days:>5}",
        f"Largest gap:     {s.largest_gap_days} calendar days "
        f"({s.suspicious_gaps} gap(s) longer than 4 days)",
        f"Checksum:        {m.checksum}",
    ]
    out.write("\n".join(lines) + "\n")
