import datetime as dt
import hashlib
from decimal import Decimal
from pathlib import Path

import pytest
from data_helpers import GOOD_ROWS, HEADER, write_csv

from speedbump.data.importer import FORMATS, ImportReport, import_csv, parse_csv_text
from speedbump.data.models import PriceAdjustment, ValidationResult

RAW = PriceAdjustment.RAW


def generic(tmp_path: Path, rows: list[str], **kwargs: object) -> ImportReport:
    path = write_csv(tmp_path, rows)
    return import_csv(path, "generic", "test", source="unit-test", adjustment=RAW, **kwargs)  # type: ignore[arg-type]


def errors(result: ValidationResult) -> list[str]:
    return [str(e) for e in result.errors]


# ---- valid data ----------------------------------------------------------------------


def test_valid_file_imports_with_provenance(tmp_path: Path) -> None:
    report = generic(tmp_path, GOOD_ROWS, retrieved_on=dt.date(2026, 12, 1))
    assert report.validation.is_valid and report.validation.warnings == []
    ds = report.dataset
    assert ds is not None
    m = ds.metadata
    assert (m.symbol, m.source, m.adjustment, m.is_synthetic) == ("TEST", "unit-test", RAW, False)
    assert (m.start, m.end, m.record_count) == (dt.date(2024, 1, 2), dt.date(2024, 1, 8), 5)
    assert m.retrieved_on == "2026-12-01"
    raw = (tmp_path / "in.csv").read_bytes()
    assert m.raw_file_sha256 == hashlib.sha256(raw).hexdigest()
    assert "in.csv" in m.source_detail
    assert ds.bars[0].close == Decimal("100.5")
    assert ds.bars[3].volume == 0  # zero volume is legitimate (e.g. a halted day)


def test_header_is_case_insensitive_and_column_order_free(tmp_path: Path) -> None:
    rows = ["101,100,99,100.5,2024-01-02,1000"]
    path = write_csv(tmp_path, rows, header="High,Open,Low,Close,DATE,Volume")
    report = import_csv(path, "generic", "x", source="s", adjustment=RAW)
    assert report.dataset is not None
    assert report.dataset.bars[0].open == Decimal("100")


def test_byte_order_mark_and_crlf_and_blank_lines_are_handled(tmp_path: Path) -> None:
    path = tmp_path / "excel.csv"
    path.write_bytes(("\ufeff" + HEADER + "\r\n" + "\r\n".join(GOOD_ROWS) + "\r\n\r\n").encode())
    report = import_csv(path, "generic", "x", source="s", adjustment=RAW)
    assert report.dataset is not None and len(report.dataset.bars) == 5


def test_unsorted_input_is_sorted_with_a_warning(tmp_path: Path) -> None:
    report = generic(tmp_path, list(reversed(GOOD_ROWS)))
    assert report.dataset is not None
    dates = [b.date for b in report.dataset.bars]
    assert dates == sorted(dates)
    assert any("chronological" in str(w) for w in report.validation.warnings)


def test_date_range_filter_is_inclusive(tmp_path: Path) -> None:
    report = generic(tmp_path, GOOD_ROWS, start=dt.date(2024, 1, 3), end=dt.date(2024, 1, 5))
    assert report.dataset is not None
    assert [b.date.day for b in report.dataset.bars] == [3, 4, 5]
    assert report.validation.rows_read == 5 and report.validation.rows_in_range == 3


def test_invalid_rows_outside_the_range_do_not_block_import(tmp_path: Path) -> None:
    rows = ["2010-01-04,-1,1,1,1,1", *GOOD_ROWS]
    assert generic(tmp_path, rows, start=dt.date(2024, 1, 1)).dataset is not None


def test_timestamp_suffix_on_dates_is_accepted(tmp_path: Path) -> None:
    rows = ["2024-01-02T00:00:00.000Z,100,101,99,100.5,1000", "2024-01-03 00:00:00,1,1,1,1,1"]
    report = generic(tmp_path, rows)
    assert report.dataset is not None
    assert [b.date.day for b in report.dataset.bars] == [2, 3]


# ---- malformed data ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("row", "expected"),
    [
        ("2024-01-02,,101,99,100,10", "[open]: missing value"),
        (",100,101,99,100,10", "[date]: missing value"),
        ("2024-02-30,100,101,99,100,10", "malformed date '2024-02-30'"),
        ("02/01/2024,100,101,99,100,10", "malformed date"),
        ("20240102,100,101,99,100,10", "malformed date"),
        ("2024-01-02,abc,101,99,100,10", "[open]: not a number: 'abc'"),
        ("2024-01-02,NaN,101,99,100,10", "not a number"),
        ("2024-01-02,100,Infinity,99,100,10", "not a number"),
        ("2024-01-02,100,101,99,1_00,10", "not a number"),
        ("2024-01-02,0,101,99,100,10", "[open]: price must be positive"),
        ("2024-01-02,100,101,-99,100,10", "[low]: price must be positive"),
        ("2024-01-02,100,101,99,100,-1", "[volume]: volume is negative"),
        ("2024-01-02,100,99,98,100.5,10", "inconsistent OHLC"),  # close above high
        ("2024-01-02,100,101,100.5,100.7,10", "inconsistent OHLC"),  # open below low
        ("2024-01-02,100,101,102,100,10", "inconsistent OHLC"),  # low above high
        ("2024-01-02,100,101", "missing value"),  # short row
    ],
)
def test_malformed_rows_are_rejected(tmp_path: Path, row: str, expected: str) -> None:
    report = generic(tmp_path, [GOOD_ROWS[1], row])
    assert report.dataset is None
    assert any(expected in e for e in errors(report.validation)), errors(report.validation)


def test_every_problem_is_reported_not_just_the_first(tmp_path: Path) -> None:
    rows = ["2024-01-02,100,99,98,100,-5", "2024-01-03,x,1,1,1,1", "bad-date,1,1,1,1,1"]
    result = generic(tmp_path, rows).validation
    messages = " | ".join(errors(result))
    for part in ("inconsistent OHLC", "volume is negative", "not a number", "malformed date"):
        assert part in messages
    assert [e.line for e in result.errors if e.field == "volume"] == [2]


def test_exact_and_conflicting_duplicates_are_detected(tmp_path: Path) -> None:
    rows = [GOOD_ROWS[0], GOOD_ROWS[0], "2024-01-02,100,105,99,104,1000"]
    result = generic(tmp_path, rows).validation
    assert errors(result) == [
        "line 3 [date]: exact duplicate of line 2 for date 2024-01-02",
        "line 4 [date]: conflicting duplicate of line 2 for date 2024-01-02",
    ]


def test_missing_columns_empty_file_and_empty_range(tmp_path: Path) -> None:
    path = write_csv(tmp_path, GOOD_ROWS, header="date,open,high,low,close")
    report = import_csv(path, "generic", "x", source="s", adjustment=RAW)
    assert "missing column(s) volume" in errors(report.validation)[0]

    empty = tmp_path / "empty.csv"
    empty.write_text("", encoding="utf-8")
    assert "file is empty" in errors(
        import_csv(empty, "generic", "x", source="s", adjustment=RAW).validation
    )[0]

    report = generic(tmp_path, GOOD_ROWS, start=dt.date(2030, 1, 1))
    assert "no valid rows" in errors(report.validation)[0]
    report = generic(tmp_path, GOOD_ROWS, start=dt.date(2024, 2, 1), end=dt.date(2024, 1, 1))
    assert "is after end" in errors(report.validation)[0]


def test_non_utf8_file_is_reported(tmp_path: Path) -> None:
    path = tmp_path / "latin1.csv"
    path.write_bytes((HEADER + "\n2024-01-02,1,1,1,1,1 caf\xe9\n").encode("latin-1"))
    report = import_csv(path, "generic", "x", source="s", adjustment=RAW)
    assert report.dataset is None and "not UTF-8" in errors(report.validation)[0]


# ---- formats and provenance arguments --------------------------------------------------


def test_tiingo_adjusted_reads_adj_columns_and_records_convention(tmp_path: Path) -> None:
    header = ("date,close,high,low,open,volume,"
              "adjClose,adjHigh,adjLow,adjOpen,adjVolume,divCash,splitFactor")
    rows = ["2024-01-02,200,202,198,199,1000,50,50.5,49.5,49.75,4000,0.0,1.0"]
    path = write_csv(tmp_path, rows, header=header)
    adjusted = import_csv(path, "tiingo-adjusted", "AAPL")
    raw = import_csv(path, "tiingo-raw", "AAPL")
    assert adjusted.dataset is not None and raw.dataset is not None
    assert adjusted.dataset.bars[0].close == Decimal("50")
    assert adjusted.dataset.metadata.adjustment is PriceAdjustment.SPLIT_AND_DIVIDEND_ADJUSTED
    assert adjusted.dataset.metadata.source == "tiingo"
    assert raw.dataset.bars[0].close == Decimal("200")
    assert raw.dataset.metadata.adjustment is RAW
    # Same rows, different meaning, so the checksums must differ.
    assert adjusted.dataset.metadata.checksum != raw.dataset.metadata.checksum


def test_alphavantage_newest_first_is_sorted(tmp_path: Path) -> None:
    rows = ["2024-01-03,10,11,9,10,5", "2024-01-02,10,11,9,10,5"]
    path = write_csv(tmp_path, rows, header="timestamp,open,high,low,close,volume")
    report = import_csv(path, "alphavantage-daily", "IBM")
    assert report.dataset is not None
    assert report.dataset.bars[0].date == dt.date(2024, 1, 2)
    assert report.dataset.metadata.adjustment is RAW


def test_provenance_arguments_are_required_and_consistent(tmp_path: Path) -> None:
    path = write_csv(tmp_path, GOOD_ROWS)
    with pytest.raises(ValueError, match="explicit source"):
        import_csv(path, "generic", "x", adjustment=RAW)
    with pytest.raises(ValueError, match="needs --adjustment"):
        import_csv(path, "generic", "x", source="s")
    with pytest.raises(ValueError, match="documented as"):
        import_csv(path, "tiingo-raw", "x", adjustment=PriceAdjustment.SPLIT_ADJUSTED)
    with pytest.raises(ValueError, match="unknown format"):
        import_csv(path, "yahoo", "x")
    with pytest.raises(ValueError, match="invalid ticker"):
        import_csv(path, "generic", "bad symbol!", source="s", adjustment=RAW)


def test_real_imports_cannot_be_labelled_synthetic(tmp_path: Path) -> None:
    path = write_csv(tmp_path, GOOD_ROWS)
    with pytest.raises(ValueError, match="real data may not use"):
        import_csv(path, "generic", "SYN-FAKE", source="s", adjustment=RAW)
    with pytest.raises(ValueError, match="real data may not use"):
        import_csv(path, "generic", "AAPL", source="synthetic", adjustment=RAW)


def test_every_format_names_all_six_fields() -> None:
    for fmt in FORMATS.values():
        assert set(fmt.columns) == {"date", "open", "high", "low", "close", "volume"}


def test_parse_csv_text_returns_nothing_when_invalid() -> None:
    bars, result = parse_csv_text(HEADER + "\n2024-01-02,1,0.5,1,1,1\n", FORMATS["generic"])
    assert bars == () and not result.is_valid
