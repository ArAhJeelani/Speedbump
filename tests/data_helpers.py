"""Small helpers shared by the data-pipeline tests.

The CSV rows written here are hand-made test fixtures, not real market observations.
"""

from pathlib import Path

HEADER = "date,open,high,low,close,volume"
GOOD_ROWS = [
    "2024-01-02,100,101,99,100.5,1000",
    "2024-01-03,100.5,102,100,101.25,1200",
    "2024-01-04,101.25,101.5,98.75,99,900",
    "2024-01-05,99,100,98,99.5,0",
    "2024-01-08,99.5,103,99.5,102.75,1500",
]


def write_csv(tmp_path: Path, rows: list[str], header: str = HEADER, name: str = "in.csv") -> Path:
    path = tmp_path / name
    path.write_text("\n".join([header, *rows]) + "\n", encoding="utf-8")
    return path
