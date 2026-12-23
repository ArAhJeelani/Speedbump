"""Save datasets to disk and load them back offline, verifying integrity on every load.

A dataset is two files side by side:
  AAPL.csv        the bars, in canonical form (one spelling per number, oldest first)
  AAPL.meta.json  provenance and the SHA-256 checksum
Plain CSV + JSON keeps the files readable, diffable, and usable without this code.
"""

import datetime as dt
import json
from itertools import pairwise
from pathlib import Path
from typing import Any

from speedbump.data.importer import FORMATS, parse_csv_text
from speedbump.data.models import (
    CSV_HEADER,
    DatasetMetadata,
    MarketDataset,
    PriceAdjustment,
    bar_to_csv_row,
    compute_checksum,
)

METADATA_SUFFIX = ".meta.json"
FORMAT_VERSION = 1


class DatasetIntegrityError(Exception):
    """Raised when stored data no longer matches its recorded checksum or metadata."""


def metadata_path(csv_path: Path) -> Path:
    return csv_path.with_name(csv_path.stem + METADATA_SUFFIX)


def save_dataset(dataset: MarketDataset, directory: Path) -> Path:
    problems = verify_dataset(dataset)
    if problems:
        raise DatasetIntegrityError("refusing to save: " + "; ".join(problems))
    directory.mkdir(parents=True, exist_ok=True)
    csv_path = directory / f"{dataset.metadata.symbol}.csv"
    rows = [CSV_HEADER, *(bar_to_csv_row(bar) for bar in dataset.bars)]
    # newline="\n" so the file bytes are identical on Windows and Linux.
    with csv_path.open("w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(rows) + "\n")
    meta = {"format_version": FORMAT_VERSION, **_metadata_to_json(dataset.metadata)}
    with metadata_path(csv_path).open("w", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(meta, indent=2, sort_keys=True) + "\n")
    return csv_path


def load_dataset(csv_path: Path) -> MarketDataset:
    """Load a saved dataset. Raises DatasetIntegrityError if anything was altered."""
    meta_file = metadata_path(csv_path)
    if not csv_path.exists() or not meta_file.exists():
        raise FileNotFoundError(f"need both {csv_path} and {meta_file}")
    try:
        raw_meta = json.loads(meta_file.read_text(encoding="utf-8"))
        metadata = _metadata_from_json(raw_meta)
    except (ValueError, KeyError, TypeError) as err:
        raise DatasetIntegrityError(f"unreadable metadata in {meta_file}: {err}") from err

    bars, result = parse_csv_text(csv_path.read_text(encoding="utf-8"), FORMATS["generic"])
    if not result.is_valid:
        details = "; ".join(str(e) for e in result.errors[:5])
        raise DatasetIntegrityError(f"stored bars in {csv_path} are invalid: {details}")
    dataset = MarketDataset(metadata, bars)
    problems = verify_dataset(dataset)
    if problems:
        raise DatasetIntegrityError(f"{csv_path}: " + "; ".join(problems))
    return dataset


def verify_dataset(dataset: MarketDataset) -> list[str]:
    """Every way the bars and the metadata could disagree. Empty list means intact."""
    m, bars = dataset.metadata, dataset.bars
    problems: list[str] = []
    if not bars:
        return ["dataset has no bars"]
    if any(a.date >= b.date for a, b in pairwise(bars)):
        problems.append("bars are not in strictly increasing date order")
    if m.record_count != len(bars):
        problems.append(f"metadata says {m.record_count} records, found {len(bars)}")
    if (m.start, m.end) != (bars[0].date, bars[-1].date):
        problems.append(
            f"metadata range {m.start}..{m.end} != data range {bars[0].date}..{bars[-1].date}"
        )
    actual = compute_checksum(m.symbol, m.source, m.adjustment, m.is_synthetic, bars)
    if actual != m.checksum:
        problems.append(
            f"checksum mismatch: recorded {m.checksum[:12]}..., actual {actual[:12]}..."
        )
    return problems


def _metadata_to_json(m: DatasetMetadata) -> dict[str, Any]:
    return {
        "symbol": m.symbol,
        "source": m.source,
        "source_detail": m.source_detail,
        "adjustment": m.adjustment.value,
        "is_synthetic": m.is_synthetic,
        "start": m.start.isoformat(),
        "end": m.end.isoformat(),
        "record_count": m.record_count,
        "checksum_sha256": m.checksum,
        "raw_file_sha256": m.raw_file_sha256,
        "retrieved_on": m.retrieved_on,
    }


def _metadata_from_json(raw: dict[str, Any]) -> DatasetMetadata:
    if raw.get("format_version") != FORMAT_VERSION:
        raise ValueError(f"unsupported format_version {raw.get('format_version')!r}")
    if not isinstance(raw["is_synthetic"], bool) or not isinstance(raw["record_count"], int):
        raise ValueError("is_synthetic must be a bool and record_count an int")
    return DatasetMetadata(
        symbol=str(raw["symbol"]),
        source=str(raw["source"]),
        source_detail=str(raw["source_detail"]),
        adjustment=PriceAdjustment(raw["adjustment"]),
        is_synthetic=raw["is_synthetic"],
        start=dt.date.fromisoformat(raw["start"]),
        end=dt.date.fromisoformat(raw["end"]),
        record_count=raw["record_count"],
        checksum=str(raw["checksum_sha256"]),
        raw_file_sha256=raw.get("raw_file_sha256"),
        retrieved_on=raw.get("retrieved_on"),
    )
