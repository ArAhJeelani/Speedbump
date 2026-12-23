"""Persistence, offline reloading, checksum integrity, and reproducibility."""

import json
from pathlib import Path

import pytest
from data_helpers import GOOD_ROWS, HEADER, write_csv

from speedbump.data.importer import import_csv
from speedbump.data.models import MarketDataset, PriceAdjustment
from speedbump.data.storage import (
    DatasetIntegrityError,
    load_dataset,
    metadata_path,
    save_dataset,
    verify_dataset,
)
from speedbump.data.synthetic import generate_synthetic


def imported(tmp_path: Path, rows: list[str], name: str = "in.csv") -> MarketDataset:
    path = write_csv(tmp_path, rows, name=name)
    report = import_csv(path, "generic", "TEST", source="unit-test", adjustment=PriceAdjustment.RAW)
    assert report.dataset is not None
    return report.dataset


def test_save_then_load_round_trips_exactly(tmp_path: Path) -> None:
    ds = imported(tmp_path, GOOD_ROWS)
    path = save_dataset(ds, tmp_path / "out")
    assert path.name == "TEST.csv" and metadata_path(path).name == "TEST.meta.json"
    assert load_dataset(path) == ds


def test_synthetic_round_trip_keeps_label(tmp_path: Path) -> None:
    ds = generate_synthetic(seed=3, days=50)
    loaded = load_dataset(save_dataset(ds, tmp_path))
    assert loaded == ds and loaded.metadata.is_synthetic


def test_identical_inputs_give_identical_files_and_checksums(tmp_path: Path) -> None:
    a = save_dataset(imported(tmp_path, GOOD_ROWS, "a.csv"), tmp_path / "a")
    b = save_dataset(imported(tmp_path, GOOD_ROWS, "b.csv"), tmp_path / "b")
    assert a.read_bytes() == b.read_bytes()
    meta_a = json.loads(metadata_path(a).read_text())
    meta_b = json.loads(metadata_path(b).read_text())
    assert meta_a["checksum_sha256"] == meta_b["checksum_sha256"]
    assert b"\r\n" not in a.read_bytes()  # same bytes on every OS


def test_equivalent_spellings_and_orderings_normalize_to_the_same_checksum(tmp_path: Path) -> None:
    base = imported(tmp_path, GOOD_ROWS, "base.csv")
    padded = [r.replace("100.5,", "100.50,").replace(",1000", ",1000.0") for r in GOOD_ROWS]
    shuffled = [GOOD_ROWS[i] for i in (3, 0, 4, 2, 1)]
    for rows, name in ((padded, "padded.csv"), (shuffled, "shuffled.csv")):
        assert imported(tmp_path, rows, name).metadata.checksum == base.metadata.checksum


def test_different_data_gives_a_different_checksum(tmp_path: Path) -> None:
    base = imported(tmp_path, GOOD_ROWS, "base.csv")
    changed = imported(tmp_path, [GOOD_ROWS[0].replace("100.5", "100.51"), *GOOD_ROWS[1:]], "c.csv")
    assert changed.metadata.checksum != base.metadata.checksum


def test_tampered_price_is_detected_on_load(tmp_path: Path) -> None:
    path = save_dataset(imported(tmp_path, GOOD_ROWS), tmp_path / "out")
    path.write_text(path.read_text().replace("101.25", "101.26", 1))
    with pytest.raises(DatasetIntegrityError, match="checksum mismatch"):
        load_dataset(path)


def test_deleted_row_is_detected_on_load(tmp_path: Path) -> None:
    path = save_dataset(imported(tmp_path, GOOD_ROWS), tmp_path / "out")
    lines = path.read_text().splitlines()
    path.write_text("\n".join(lines[:-1]) + "\n")
    with pytest.raises(DatasetIntegrityError, match="records"):
        load_dataset(path)


def test_relabelling_synthetic_data_as_real_is_detected(tmp_path: Path) -> None:
    path = save_dataset(generate_synthetic(seed=1, days=20), tmp_path)
    meta = json.loads(metadata_path(path).read_text())
    meta["is_synthetic"] = False
    metadata_path(path).write_text(json.dumps(meta))
    with pytest.raises(DatasetIntegrityError, match="checksum mismatch"):
        load_dataset(path)


def test_corrupted_bars_or_metadata_are_reported(tmp_path: Path) -> None:
    path = save_dataset(imported(tmp_path, GOOD_ROWS), tmp_path / "out")
    good_csv = path.read_text()

    path.write_text(good_csv.replace("99.5,0", "99.5,-1"))
    with pytest.raises(DatasetIntegrityError, match="invalid"):
        load_dataset(path)

    path.write_text(good_csv)
    metadata_path(path).write_text("{not json")
    with pytest.raises(DatasetIntegrityError, match="unreadable metadata"):
        load_dataset(path)


def test_missing_metadata_file(tmp_path: Path) -> None:
    path = write_csv(tmp_path, GOOD_ROWS, header=HEADER)
    with pytest.raises(FileNotFoundError):
        load_dataset(path)


def test_verify_reports_every_disagreement(tmp_path: Path) -> None:
    ds = imported(tmp_path, GOOD_ROWS)
    broken = MarketDataset(ds.metadata, ds.bars[:-1])
    problems = verify_dataset(broken)
    assert any("records" in p for p in problems)
    assert any("range" in p for p in problems)
    assert any("checksum" in p for p in problems)
    with pytest.raises(DatasetIntegrityError, match="refusing to save"):
        save_dataset(broken, tmp_path / "x")
