"""Download daily bars from Twelve Data's time_series API (standard library only).

Why Twelve Data: of the providers checked (see docs/RESEARCH_REPORT.md), it is the only
one whose free plan both serves long daily histories and whose terms allow storing the
data for internal use. Its terms forbid redistribution, so downloads go to the
git-ignored data/ folder and are never committed.

Verified API behaviour (docs and a live request with the public demo key):
- GET https://api.twelvedata.com/time_series?symbol=..&interval=1day&apikey=..
- `adjust` = all | splits | dividends | none (default splits). "all" is documented only
  as adjusting for "all" corporate actions; we record it as split+dividend adjusted.
- At most 5000 rows per request; values are strings, newest first.
- Errors come back as JSON {"status": "error", "code": 401, "message": ...}.

The API key is read from the TWELVEDATA_API_KEY environment variable and is never
printed, logged, or written to disk. If the key is missing or a request fails, the
download fails loudly: there is no fallback to synthetic data.
"""

import datetime as dt
import hashlib
import json
import os
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from speedbump.data.importer import FORMATS, normalize_symbol, parse_csv_text
from speedbump.data.models import MarketDataset, PriceAdjustment, build_dataset
from speedbump.data.storage import save_dataset

API_URL = "https://api.twelvedata.com/time_series"
KEY_ENV = "TWELVEDATA_API_KEY"
SOURCE = "twelvedata"
MAX_ROWS = 5000  # the API's per-request limit
ADJUSTMENTS = {
    "all": PriceAdjustment.SPLIT_AND_DIVIDEND_ADJUSTED,
    "splits": PriceAdjustment.SPLIT_ADJUSTED,
    "none": PriceAdjustment.RAW,
}

Fetch = Callable[[str], bytes]


class ProviderError(RuntimeError):
    """The provider could not deliver valid data. Never answered with substitute data."""


def api_key(environ: Mapping[str, str] = os.environ) -> str:
    key = environ.get(KEY_ENV, "").strip()
    if not key:
        raise ProviderError(
            f"no API key: set the {KEY_ENV} environment variable (free key at "
            "twelvedata.com). Nothing was downloaded, and no substitute data was used."
        )
    return key


def build_url(symbol: str, start: dt.date, end: dt.date, adjust: str, key: str) -> str:
    query = urllib.parse.urlencode({
        "symbol": symbol, "interval": "1day", "start_date": start.isoformat(),
        "end_date": end.isoformat(), "adjust": adjust, "outputsize": MAX_ROWS,
        "order": "asc", "format": "JSON", "apikey": key,
    })
    return f"{API_URL}?{query}"


def http_fetch(url: str) -> bytes:
    try:
        with urllib.request.urlopen(url, timeout=30) as response:
            body: bytes = response.read()
            return body
    except urllib.error.HTTPError as err:
        # Twelve Data puts its explanation in the body; the URL (with the key) is not
        # included in the message.
        return err.read() or json.dumps({"status": "error", "code": err.code,
                                         "message": str(err)}).encode()
    except urllib.error.URLError as err:
        raise ProviderError(f"network error contacting Twelve Data: {err.reason}") from None


def parse_response(body: bytes) -> list[dict[str, str]]:
    """The `values` rows, oldest first. Raises ProviderError for any error response."""
    try:
        payload = json.loads(body)
    except ValueError:
        raise ProviderError("Twelve Data returned something that is not JSON") from None
    if not isinstance(payload, dict) or payload.get("status") != "ok":
        message = payload.get("message", "unknown error") if isinstance(payload, dict) else ""
        code = payload.get("code", "?") if isinstance(payload, dict) else "?"
        raise ProviderError(f"Twelve Data error {code}: {message}")
    values = payload.get("values")
    if not isinstance(values, list) or not values:
        raise ProviderError("Twelve Data returned no price rows for this request")
    return sorted(values, key=lambda row: str(row.get("datetime", "")))


def to_csv_text(values: list[dict[str, str]]) -> str:
    """Convert to the generic CSV layout so the normal strict validator checks it."""
    lines = ["date,open,high,low,close,volume"]
    for row in values:
        lines.append(",".join(str(row.get(k, "")) for k in
                              ("datetime", "open", "high", "low", "close", "volume")))
    return "\n".join(lines) + "\n"


@dataclass(frozen=True, slots=True)
class DownloadReport:
    dataset: MarketDataset
    path: Path
    raw_path: Path
    warnings: list[str]
    missing_weekdays: int  # weekdays with no bar: market holidays, or genuinely missing


def missing_weekdays(dataset: MarketDataset) -> int:
    have = {b.date for b in dataset.bars}
    day, count = dataset.metadata.start, 0
    while day <= dataset.metadata.end:
        if day.weekday() < 5 and day not in have:
            count += 1
        day += dt.timedelta(days=1)
    return count


def download(symbol: str, start: dt.date, end: dt.date, data_dir: Path, *,
             adjust: str = "all", key: str, fetch: Fetch = http_fetch,
             retrieved_at: dt.datetime) -> DownloadReport:
    """Fetch, validate, and save one symbol. Saves the raw response too, for provenance."""
    if adjust not in ADJUSTMENTS:
        raise ValueError(f"adjust must be one of {', '.join(ADJUSTMENTS)}")
    if start > end:
        raise ValueError(f"start {start} is after end {end}")
    symbol = normalize_symbol(symbol)
    body = fetch(build_url(symbol, start, end, adjust, key))
    values = parse_response(body)

    warnings = []
    if len(values) >= MAX_ROWS:
        warnings.append(f"{symbol}: got {len(values)} rows, the per-request maximum; the "
                        "history may be truncated. Use a shorter date range.")
    bars, result = parse_csv_text(to_csv_text(values), FORMATS["generic"], start, end)
    if not result.is_valid:
        details = "; ".join(str(e) for e in result.errors[:5])
        raise ProviderError(f"{symbol}: downloaded data failed validation: {details}")
    warnings += [f"{symbol}: {w}" for w in result.warnings]

    raw_dir = data_dir / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)
    raw_path = raw_dir / f"{symbol}_{SOURCE}_{adjust}.json"
    raw_path.write_bytes(body)  # the response holds no API key

    dataset = build_dataset(
        symbol=symbol,
        source=SOURCE,
        source_detail=(f"{API_URL} interval=1day adjust={adjust} "
                       f"start={start} end={end} (raw response {raw_path.name})"),
        adjustment=ADJUSTMENTS[adjust],
        is_synthetic=False,
        bars=bars,
        raw_file_sha256=hashlib.sha256(body).hexdigest(),
        retrieved_on=retrieved_at.isoformat(timespec="seconds"),
    )
    path = save_dataset(dataset, data_dir / "processed")
    return DownloadReport(dataset, path, raw_path, warnings, missing_weekdays(dataset))


@dataclass(frozen=True, slots=True)
class Universe:
    symbols: tuple[str, ...]
    start: dt.date
    end: dt.date
    adjust: str


def load_universe(path: Path) -> Universe:
    raw = json.loads(path.read_text(encoding="utf-8"))
    return Universe(
        symbols=tuple(entry["symbol"] for entry in raw["symbols"]),
        start=dt.date.fromisoformat(raw["start"]),
        end=dt.date.fromisoformat(raw["end"]),
        adjust=raw.get("adjust", "all"),
    )
