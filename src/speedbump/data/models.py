"""Typed data models shared by every part of the data pipeline.

Prices and volumes are Decimal, not float and not integer cents:
- floats cannot represent most decimal prices exactly, so checksums would depend on
  how a number happened to round;
- integer cents cannot hold adjusted prices, which routinely have 4+ decimal places.
Decimal keeps exactly the digits the source file contained.
"""

import datetime as dt
import hashlib
from dataclasses import dataclass, field
from decimal import Decimal
from enum import StrEnum
from itertools import pairwise

SYNTHETIC_SOURCE = "synthetic"
SYNTHETIC_PREFIX = "SYN-"
CHECKSUM_VERSION = "speedbump-dataset-v1"


class PriceAdjustment(StrEnum):
    RAW = "raw"  # as traded on the day
    SPLIT_ADJUSTED = "split_adjusted"
    SPLIT_AND_DIVIDEND_ADJUSTED = "split_and_dividend_adjusted"
    UNKNOWN = "unknown"  # source did not document it; stated honestly rather than guessed


@dataclass(frozen=True, slots=True)
class Bar:
    """One trading day of OHLCV data."""

    date: dt.date
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal  # Decimal because split-adjusted volumes can be fractional


@dataclass(frozen=True, slots=True)
class DatasetMetadata:
    symbol: str
    source: str  # who produced the numbers, e.g. "tiingo" or "synthetic"
    source_detail: str  # where exactly: file name, URL, or generator parameters
    adjustment: PriceAdjustment
    is_synthetic: bool
    start: dt.date
    end: dt.date
    record_count: int
    checksum: str  # SHA-256 of the canonical content, see canonical_text()
    raw_file_sha256: str | None = None  # hash of the exact input file, for provenance
    retrieved_on: str | None = None  # when the researcher downloaded it (user-supplied)


@dataclass(frozen=True, slots=True)
class MarketDataset:
    metadata: DatasetMetadata
    bars: tuple[Bar, ...]


@dataclass(frozen=True, slots=True)
class ValidationIssue:
    message: str
    line: int | None = None  # 1-based line in the source file (header is line 1)
    field: str | None = None

    def __str__(self) -> str:
        where = f"line {self.line}" if self.line is not None else "file"
        what = f" [{self.field}]" if self.field else ""
        return f"{where}{what}: {self.message}"


@dataclass(slots=True)
class ValidationResult:
    errors: list[ValidationIssue] = field(default_factory=list)
    warnings: list[ValidationIssue] = field(default_factory=list)
    rows_read: int = 0
    rows_in_range: int = 0

    @property
    def is_valid(self) -> bool:
        return not self.errors


@dataclass(frozen=True, slots=True)
class Partition:
    name: str
    bars: tuple[Bar, ...]

    @property
    def start(self) -> dt.date:
        return self.bars[0].date

    @property
    def end(self) -> dt.date:
        return self.bars[-1].date

    def __len__(self) -> int:
        return len(self.bars)


@dataclass(frozen=True, slots=True)
class ResearchSplit:
    """Train, validation, and held-out test partitions of one dataset, in time order."""

    dataset_checksum: str  # ties every result back to the exact data it came from
    train: Partition
    validation: Partition
    test: Partition

    def partitions(self) -> tuple[Partition, Partition, Partition]:
        return (self.train, self.validation, self.test)


# ---- canonical form and checksum -----------------------------------------------------

CSV_HEADER = "date,open,high,low,close,volume"


def format_decimal(value: Decimal) -> str:
    """One spelling per number, so '100.50' and '100.5' hash identically.
    normalize() strips trailing zeros; format 'f' avoids exponents like '1E+2'."""
    return format(value.normalize(), "f")


def bar_to_csv_row(bar: Bar) -> str:
    return ",".join(
        [bar.date.isoformat()]
        + [format_decimal(v) for v in (bar.open, bar.high, bar.low, bar.close, bar.volume)]
    )


def canonical_text(
    symbol: str, source: str, adjustment: PriceAdjustment, is_synthetic: bool,
    bars: tuple[Bar, ...],
) -> str:
    """The exact text that is hashed. It includes the labels that change what the data
    *means* (symbol, source, adjustment, synthetic flag), so relabelling synthetic data as
    real changes the checksum. It excludes file paths and download dates, so the same
    data imported from a different folder or on a different day hashes the same."""
    lines = [
        CHECKSUM_VERSION,
        f"symbol={symbol}",
        f"source={source}",
        f"adjustment={adjustment.value}",
        f"synthetic={'true' if is_synthetic else 'false'}",
        CSV_HEADER,
        *(bar_to_csv_row(bar) for bar in bars),
    ]
    return "\n".join(lines) + "\n"


def compute_checksum(
    symbol: str, source: str, adjustment: PriceAdjustment, is_synthetic: bool,
    bars: tuple[Bar, ...],
) -> str:
    text = canonical_text(symbol, source, adjustment, is_synthetic, bars)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def build_dataset(
    symbol: str,
    source: str,
    source_detail: str,
    adjustment: PriceAdjustment,
    is_synthetic: bool,
    bars: tuple[Bar, ...],
    raw_file_sha256: str | None = None,
    retrieved_on: str | None = None,
) -> MarketDataset:
    """The only way datasets are created, so every dataset obeys the same rules."""
    if not bars:
        raise ValueError("a dataset needs at least one bar")
    if any(a.date >= b.date for a, b in pairwise(bars)):
        raise ValueError("bars must be in strictly increasing date order")
    check_synthetic_label(symbol, source, is_synthetic)
    metadata = DatasetMetadata(
        symbol=symbol,
        source=source,
        source_detail=source_detail,
        adjustment=adjustment,
        is_synthetic=is_synthetic,
        start=bars[0].date,
        end=bars[-1].date,
        record_count=len(bars),
        checksum=compute_checksum(symbol, source, adjustment, is_synthetic, bars),
        raw_file_sha256=raw_file_sha256,
        retrieved_on=retrieved_on,
    )
    return MarketDataset(metadata, bars)


def check_synthetic_label(symbol: str, source: str, is_synthetic: bool) -> None:
    """Synthetic data must be impossible to mistake for real observations: it always has
    source 'synthetic' and a 'SYN-' symbol, and real data may use neither."""
    looks_synthetic = source == SYNTHETIC_SOURCE or symbol.startswith(SYNTHETIC_PREFIX)
    if is_synthetic and not (source == SYNTHETIC_SOURCE and symbol.startswith(SYNTHETIC_PREFIX)):
        raise ValueError(
            f"synthetic data needs source '{SYNTHETIC_SOURCE}' and a '{SYNTHETIC_PREFIX}' symbol"
        )
    if not is_synthetic and looks_synthetic:
        raise ValueError(
            f"real data may not use source '{SYNTHETIC_SOURCE}' or a '{SYNTHETIC_PREFIX}' symbol"
        )
