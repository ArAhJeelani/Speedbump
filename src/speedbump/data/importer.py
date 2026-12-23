"""Import historical daily OHLCV data from CSV files, validating every row.

The importer is strict: if any row is invalid, no dataset is produced and every problem
is reported at once. Silently dropping or "fixing" rows would make research results
depend on repairs nobody can see. It also never falls back to synthetic data.
"""

import csv
import datetime as dt
import hashlib
import io
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from itertools import pairwise
from pathlib import Path

from speedbump.data.models import (
    Bar,
    MarketDataset,
    PriceAdjustment,
    ValidationIssue,
    ValidationResult,
    build_dataset,
)

FIELDS = ("date", "open", "high", "low", "close", "volume")
PRICE_FIELDS = ("open", "high", "low", "close")
_NUMBER = re.compile(r"^-?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?$")
# Daily data: keep the calendar date; some providers append a midnight timestamp.
_DATE = re.compile(r"^(\d{4}-\d{2}-\d{2})(?:[T ][0-9:.]+(?:Z|[+-]\d{2}:?\d{2})?)?$")
_SYMBOL = re.compile(r"^[A-Z0-9^][A-Z0-9.\-^=]{0,19}$")


@dataclass(frozen=True, slots=True)
class CsvFormat:
    """How to read one provider's CSV: which header names hold which field, and what
    the provider documents about adjustment. None means the researcher must say."""

    name: str
    source: str | None
    columns: dict[str, str]
    adjustment: PriceAdjustment | None
    note: str


_PLAIN = {f: f for f in FIELDS}
FORMATS: dict[str, CsvFormat] = {
    "generic": CsvFormat(
        "generic", None, _PLAIN, None,
        "Header date,open,high,low,close,volume in any case and column order. "
        "--source and --adjustment are required because the file cannot tell us.",
    ),
    "tiingo-raw": CsvFormat(
        "tiingo-raw", "tiingo", _PLAIN, PriceAdjustment.RAW,
        "Tiingo end-of-day unadjusted fields (open..volume). Field names are from "
        "Tiingo's EOD documentation.",
    ),
    "tiingo-adjusted": CsvFormat(
        "tiingo-adjusted", "tiingo",
        {"date": "date", "open": "adjOpen", "high": "adjHigh", "low": "adjLow",
         "close": "adjClose", "volume": "adjVolume"},
        PriceAdjustment.SPLIT_AND_DIVIDEND_ADJUSTED,
        "Tiingo adj* fields. Tiingo documents CRSP-style adjustment for splits and "
        "dividends.",
    ),
    "alphavantage-daily": CsvFormat(
        "alphavantage-daily", "alphavantage",
        {"date": "timestamp", "open": "open", "high": "high", "low": "low",
         "close": "close", "volume": "volume"},
        PriceAdjustment.RAW,
        "Alpha Vantage TIME_SERIES_DAILY with datatype=csv. Documented as raw "
        "(as-traded). The 'timestamp' header name is assumed, not verified.",
    ),
}


@dataclass(frozen=True, slots=True)
class ImportReport:
    validation: ValidationResult
    dataset: MarketDataset | None  # None whenever validation failed


def normalize_symbol(symbol: str) -> str:
    cleaned = symbol.strip().upper()
    if not _SYMBOL.match(cleaned):
        raise ValueError(f"invalid ticker symbol {symbol!r}")
    return cleaned


def parse_iso_date(text: str) -> dt.date:
    """Strict YYYY-MM-DD. date.fromisoformat alone also accepts forms like '20200102'."""
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text.strip()):
        raise ValueError(f"expected a date like 2020-01-31, got {text!r}")
    return dt.date.fromisoformat(text.strip())


def import_csv(
    path: Path,
    format_name: str,
    symbol: str,
    *,
    source: str | None = None,
    adjustment: PriceAdjustment | None = None,
    start: dt.date | None = None,
    end: dt.date | None = None,
    retrieved_on: dt.date | None = None,
) -> ImportReport:
    """Read, validate, and normalize one CSV file into a dataset.

    Raises ValueError for bad *arguments* (unknown format, missing provenance). Problems
    in the *file* are reported in the returned ValidationResult instead.
    """
    fmt = FORMATS.get(format_name)
    if fmt is None:
        raise ValueError(f"unknown format {format_name!r}; choose from {', '.join(FORMATS)}")
    symbol = normalize_symbol(symbol)
    source = (source or fmt.source or "").strip()
    if not source:
        raise ValueError(f"format '{fmt.name}' needs an explicit source (--source)")
    if fmt.adjustment is not None and adjustment not in (None, fmt.adjustment):
        raise ValueError(
            f"format '{fmt.name}' is documented as {fmt.adjustment.value}, not {adjustment}"
        )
    adjustment = adjustment or fmt.adjustment
    if adjustment is None:
        raise ValueError(f"format '{fmt.name}' needs --adjustment (raw, split_adjusted, ...)")

    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8-sig")  # -sig drops the byte-order mark Excel adds
    except UnicodeDecodeError as err:
        result = ValidationResult(errors=[ValidationIssue(f"file is not UTF-8 text: {err}")])
        return ImportReport(result, None)

    bars, result = parse_csv_text(text, fmt, start, end)
    if not result.is_valid:
        return ImportReport(result, None)
    dataset = build_dataset(
        symbol=symbol,
        source=source,
        source_detail=f"{path.name} (format {fmt.name})",
        adjustment=adjustment,
        is_synthetic=False,
        bars=bars,
        raw_file_sha256=hashlib.sha256(raw).hexdigest(),
        retrieved_on=retrieved_on.isoformat() if retrieved_on else None,
    )
    return ImportReport(result, dataset)


def parse_csv_text(
    text: str, fmt: CsvFormat, start: dt.date | None = None, end: dt.date | None = None
) -> tuple[tuple[Bar, ...], ValidationResult]:
    """Parse and validate CSV text. Returns bars sorted by date (empty if invalid)."""
    result = ValidationResult()
    if start is not None and end is not None and start > end:
        result.errors.append(ValidationIssue(f"start {start} is after end {end}"))
        return (), result

    reader = csv.reader(io.StringIO(text))
    header = next(reader, None)
    if header is None:
        result.errors.append(ValidationIssue("file is empty"))
        return (), result
    index = {name.strip().lower(): i for i, name in enumerate(header)}
    missing = [col for col in fmt.columns.values() if col.lower() not in index]
    if missing:
        result.errors.append(ValidationIssue(
            f"missing column(s) {', '.join(missing)}; header was: {', '.join(header)}", line=1
        ))
        return (), result
    positions = {f: index[col.lower()] for f, col in fmt.columns.items()}

    rows: list[tuple[int, Bar]] = []
    for row in reader:
        if not any(cell.strip() for cell in row):
            continue  # blank lines carry no data
        result.rows_read += 1
        bar = _parse_row(row, positions, reader.line_num, result, start, end)
        if bar is not None:
            rows.append((reader.line_num, bar))
    result.rows_in_range = len(rows)

    _check_duplicates(rows, result)
    if any(a.date > b.date for (_, a), (_, b) in pairwise(rows)):
        result.warnings.append(ValidationIssue(
            "rows were not in chronological order (for example newest first); "
            "they were sorted oldest first"
        ))
    if not rows and result.is_valid:
        result.errors.append(ValidationIssue("no valid rows inside the requested date range"))
    if not result.is_valid:
        return (), result
    # sorted() on dates is O(n log n); Python's sort is stable, though dates are unique here.
    return tuple(sorted((bar for _, bar in rows), key=lambda b: b.date)), result


def _parse_row(
    row: list[str],
    positions: dict[str, int],
    line: int,
    result: ValidationResult,
    start: dt.date | None,
    end: dt.date | None,
) -> Bar | None:
    cells: dict[str, str] = {}
    for f, i in positions.items():
        value = row[i].strip() if i < len(row) else ""
        if not value:
            result.errors.append(ValidationIssue("missing value", line, f))
        cells[f] = value
    if not cells["date"]:
        return None

    match = _DATE.match(cells["date"])
    try:
        if match is None:
            raise ValueError
        date = dt.date.fromisoformat(match.group(1))
    except ValueError:
        result.errors.append(ValidationIssue(f"malformed date {cells['date']!r}", line, "date"))
        return None
    # Rows outside the research window are skipped before value checks: a bad row from
    # 1985 should not block a 2015-2024 study. Malformed dates cannot be placed, so they
    # always count as errors.
    if (start is not None and date < start) or (end is not None and date > end):
        return None

    values: dict[str, Decimal] = {}
    for f in (*PRICE_FIELDS, "volume"):
        if not cells[f]:
            continue  # already reported as missing
        number = _parse_number(cells[f])
        if number is None:
            result.errors.append(ValidationIssue(f"not a number: {cells[f]!r}", line, f))
        elif f in PRICE_FIELDS and number <= 0:
            result.errors.append(ValidationIssue(f"price must be positive, got {number}", line, f))
        elif f == "volume" and number < 0:
            result.errors.append(ValidationIssue(f"volume is negative: {number}", line, f))
        else:
            values[f] = number
    # Check OHLC whenever all four prices parsed, even if the volume was bad, so one
    # pass reports every problem on the row.
    ohlc_ok = False
    if all(f in values for f in PRICE_FIELDS):
        o, h, low, c = values["open"], values["high"], values["low"], values["close"]
        ohlc_ok = h >= max(o, c, low) and low <= min(o, c)
        if not ohlc_ok:
            result.errors.append(ValidationIssue(
                f"inconsistent OHLC: open={o} high={h} low={low} close={c} "
                "(need low <= open, close <= high)", line,
            ))
    if not ohlc_ok or "volume" not in values:
        return None
    return Bar(date, o, h, low, c, values["volume"])


def _parse_number(text: str) -> Decimal | None:
    # The regex rejects things Decimal would accept but no price file should contain:
    # 'NaN', 'Infinity', '1_000'.
    if not _NUMBER.match(text):
        return None
    try:
        return Decimal(text)
    except InvalidOperation:
        return None


def _check_duplicates(rows: list[tuple[int, Bar]], result: ValidationResult) -> None:
    # A dict keyed by date makes this one O(n) pass instead of comparing every pair.
    first_seen: dict[dt.date, tuple[int, Bar]] = {}
    for line, bar in rows:
        if bar.date in first_seen:
            other_line, other = first_seen[bar.date]
            kind = "exact duplicate" if other == bar else "conflicting duplicate"
            result.errors.append(ValidationIssue(
                f"{kind} of line {other_line} for date {bar.date}", line, "date"
            ))
        else:
            first_seen[bar.date] = (line, bar)
