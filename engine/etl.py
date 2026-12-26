"""Cache-aware ETL for Philadelphia Fed RTDSM ROUTPUT first/second/third releases."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import openpyxl
import pandas as pd

OFFICIAL_LANDING_URL = (
    "https://www.philadelphiafed.org/surveys-and-data/real-time-data-research/"
    "real-time-data-set-for-macroeconomists"
)
OFFICIAL_RELEASES_PAGE_URL = (
    "https://www.philadelphiafed.org/surveys-and-data/real-time-data-research/"
    "first-second-third-release-values"
)
OFFICIAL_SOURCE_URL = (
    "https://www.philadelphiafed.org/-/media/FRBP/Assets/Surveys-And-Data/"
    "real-time-data/data-files/xlsx/routput_first_second_third.xlsx"
)

REPO_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = REPO_ROOT / "data"
CACHE_DIR = DATA_DIR / "cache"
DEFAULT_CACHE_XLSX_PATH = CACHE_DIR / "routput_first_second_third.xlsx"
DEFAULT_CACHE_PDF_PATH = CACHE_DIR / "Documentation_First_Second_Third_Release_Values.pdf"
DEFAULT_NORMALIZED_CSV_PATH = DATA_DIR / "routput_releases.csv"
DEFAULT_PROVENANCE_PATH = DATA_DIR / "provenance.json"

_QUARTER_RE = re.compile(r"^(\d{4}):Q([1-4])$")
_QUARTER_END_MONTH_DAY = {
    1: (3, 31),
    2: (6, 30),
    3: (9, 30),
    4: (12, 31),
}
_MISSING_MARKERS = {"", "#N/A", "N/A", "NA", "NAN", "NULL", "."}
_EXPECTED_HEADERS = ["Date", "First", "Second", "Third", "Most_Recent"]


@dataclass(frozen=True)
class ETLResult:
    """Outputs and provenance produced by an ETL run."""

    dataframe: pd.DataFrame
    provenance: dict[str, Any]
    csv_path: Path
    provenance_path: Path


def quarter_to_iso_end(quarter_str: str) -> str:
    """Convert a ``YYYY:Qn`` quarter label into an ISO quarter-end ``YYYY-MM-DD`` date."""
    if not isinstance(quarter_str, str):
        raise ValueError(f"Expected quarter string, got {type(quarter_str).__name__}")
    match = _QUARTER_RE.match(quarter_str.strip())
    if match is None:
        raise ValueError(f"Invalid quarter format {quarter_str!r}; expected YYYY:Qn")
    year = int(match.group(1))
    quarter = int(match.group(2))
    month, day = _QUARTER_END_MONTH_DAY[quarter]
    return f"{year:04d}-{month:02d}-{day:02d}"


def sha256_bytes(payload: bytes) -> str:
    """Return lowercase hexadecimal SHA-256 digest of a byte buffer."""
    return hashlib.sha256(payload).hexdigest()


def sha256_file(path: Path) -> str:
    """Return lowercase hexadecimal SHA-256 digest of a file on disk."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _validate_xlsx_payload(payload: bytes, content_type: str | None) -> None:
    """Verify the downloaded payload looks like a non-empty OpenXML workbook."""
    if len(payload) < 512:
        raise ValueError(f"Downloaded payload too small ({len(payload)} bytes) to be an XLSX file")
    if not payload.startswith(b"PK\x03\x04"):
        raise ValueError("Downloaded payload does not have XLSX ZIP signature")
    if content_type and "html" in content_type.lower():
        raise ValueError(f"Unexpected HTML content-type for workbook download: {content_type}")


def download_with_retries(
    url: str = OFFICIAL_SOURCE_URL,
    *,
    client: httpx.Client | None = None,
    timeout: float = 20.0,
    max_retries: int = 3,
    backoff_seconds: float = 0.5,
) -> bytes:
    """Download an official source workbook with timeouts and exponential backoff retries."""
    if max_retries < 1:
        raise ValueError("max_retries must be >= 1")

    owns_client = client is None
    active_client = client or httpx.Client(timeout=timeout, follow_redirects=True)
    last_error: Exception | None = None
    try:
        for attempt in range(max_retries):
            try:
                response = active_client.get(url)
                if response.status_code in {429, 500, 502, 503, 504}:
                    raise httpx.HTTPStatusError(
                        f"Transient HTTP status {response.status_code}",
                        request=response.request,
                        response=response,
                    )
                response.raise_for_status()
                payload = response.content
                _validate_xlsx_payload(payload, response.headers.get("content-type"))
                return payload
            except (httpx.HTTPError, ValueError) as exc:
                last_error = exc
                if attempt + 1 < max_retries and backoff_seconds > 0:
                    time.sleep(backoff_seconds * (2**attempt))
    finally:
        if owns_client:
            active_client.close()

    raise RuntimeError(
        f"Failed to download {url} after {max_retries} attempt(s): {last_error}"
    ) from last_error


def fetch_or_load_workbook(
    cache_path: Path = DEFAULT_CACHE_XLSX_PATH,
    *,
    refresh: bool = False,
    allow_network: bool = False,
    source_url: str = OFFICIAL_SOURCE_URL,
    client: httpx.Client | None = None,
    timeout: float = 20.0,
    max_retries: int = 3,
    backoff_seconds: float = 0.5,
) -> tuple[Path, dict[str, Any]]:
    """Return path to a cached official workbook, downloading only when requested/allowed."""
    if cache_path.exists() and not refresh:
        return cache_path, {
            "cache_hit": True,
            "refreshed": False,
            "source_url": source_url,
            "cache_path": str(cache_path),
            "xlsx_sha256": sha256_file(cache_path),
            "xlsx_bytes": cache_path.stat().st_size,
        }

    if not allow_network:
        raise FileNotFoundError(
            f"Cached workbook not found at {cache_path} and network fetch is disabled."
        )

    payload = download_with_retries(
        source_url,
        client=client,
        timeout=timeout,
        max_retries=max_retries,
        backoff_seconds=backoff_seconds,
    )
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = cache_path.with_suffix(".xlsx.tmp")
    tmp_path.write_bytes(payload)
    tmp_path.replace(cache_path)

    return cache_path, {
        "cache_hit": False,
        "refreshed": True,
        "source_url": source_url,
        "cache_path": str(cache_path),
        "xlsx_sha256": sha256_bytes(payload),
        "xlsx_bytes": len(payload),
    }


def _parse_release_cell(value: Any) -> float:
    """Parse a workbook numeric cell without fabricating zeros for missing markers."""
    if value is None or isinstance(value, bool):
        return float("nan")
    if isinstance(value, (int, float)):
        numeric = float(value)
        return numeric if math.isfinite(numeric) else float("nan")
    if isinstance(value, str):
        cleaned = value.strip()
        if cleaned.upper() in _MISSING_MARKERS:
            return float("nan")
        try:
            numeric = float(cleaned)
        except ValueError as exc:
            raise ValueError(f"Unparseable release value {value!r}") from exc
        return numeric if math.isfinite(numeric) else float("nan")
    raise ValueError(f"Unsupported cell type {type(value).__name__}: {value!r}")


def _extract_notes_metadata(workbook: openpyxl.Workbook) -> dict[str, str]:
    """Extract metadata lines from the workbook NOTES worksheet when present."""
    if "NOTES" not in workbook.sheetnames:
        return {}
    sheet = workbook["NOTES"]
    notes: dict[str, str] = {}
    lines: list[str] = []
    for row in range(1, sheet.max_row + 1):
        val = sheet.cell(row, 1).value
        if isinstance(val, str) and val.strip():
            text = val.strip()
            lines.append(text)
            if ":" in text:
                key, rest = text.split(":", 1)
                norm_key = key.strip().lower().replace(" ", "_")
                notes[norm_key] = rest.strip()
    if lines:
        notes["series_title"] = lines[0]
    return notes


def parse_routput_workbook(xlsx_path: Path) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Parse worksheet DATA from the official Philadelphia Fed ROUTPUT workbook."""
    workbook = openpyxl.load_workbook(xlsx_path, data_only=True, read_only=True)
    try:
        if "DATA" not in workbook.sheetnames:
            raise ValueError(f"Expected 'DATA' worksheet in {xlsx_path}")
        notes_meta = _extract_notes_metadata(workbook)
        sheet = workbook["DATA"]
        row_iter = sheet.iter_rows(values_only=True)

        header_found = False
        records: list[dict[str, Any]] = []
        for row in row_iter:
            cells = list(row[:5])
            if len(cells) < 5:
                continue
            normalized = [str(c).strip() if c is not None else "" for c in cells]
            if not header_found:
                if normalized == _EXPECTED_HEADERS:
                    header_found = True
                continue

            raw_quarter = cells[0]
            if raw_quarter is None or (isinstance(raw_quarter, str) and not raw_quarter.strip()):
                continue
            quarter = str(raw_quarter).strip()
            iso_date = quarter_to_iso_end(quarter)
            first = _parse_release_cell(cells[1])
            second = _parse_release_cell(cells[2])
            third = _parse_release_cell(cells[3])
            most_recent = _parse_release_cell(cells[4])

            records.append(
                {
                    "date": iso_date,
                    "quarter": quarter,
                    "first": first,
                    "second": second,
                    "third": third,
                    "most_recent": most_recent,
                }
            )
    finally:
        workbook.close()

    if not header_found:
        raise ValueError(f"Could not locate header {_EXPECTED_HEADERS} in DATA sheet")
    if not records:
        raise ValueError("No dated observations parsed from DATA sheet")

    df = pd.DataFrame.from_records(records)
    periods = pd.PeriodIndex(df["quarter"].str.replace(":", "", regex=False), freq="Q")
    if not periods.is_monotonic_increasing or not periods.is_unique:
        raise ValueError("Parsed observations must be strictly chronological and unique")
    expected_periods = pd.period_range(periods.min(), periods.max(), freq="Q")
    if len(expected_periods) != len(periods) or not (periods == expected_periods).all():
        raise ValueError("Parsed observations contain calendar quarter gaps")

    df["revision_1_2"] = df["second"] - df["first"]
    df["revision_1_3"] = df["third"] - df["first"]
    df["revision_2_3"] = df["third"] - df["second"]
    df["revision_1_most_recent"] = df["most_recent"] - df["first"]
    df["complete_triplet"] = df[["first", "second", "third"]].notna().all(axis=1)
    return df, notes_meta


def load_normalized_dataset(csv_path: Path = DEFAULT_NORMALIZED_CSV_PATH) -> pd.DataFrame:
    """Load the checked-in normalized release CSV without collapsing calendar rows."""
    if not csv_path.exists():
        raise FileNotFoundError(f"Normalized dataset not found at {csv_path}")
    df = pd.read_csv(
        csv_path,
        dtype={
            "date": "string",
            "quarter": "string",
            "first": "float64",
            "second": "float64",
            "third": "float64",
            "most_recent": "float64",
            "revision_1_2": "float64",
            "revision_1_3": "float64",
            "revision_2_3": "float64",
            "revision_1_most_recent": "float64",
            "complete_triplet": "boolean",
        },
        keep_default_na=True,
    )
    periods = pd.PeriodIndex(df["quarter"].astype(str).str.replace(":", "", regex=False), freq="Q")
    if not periods.is_monotonic_increasing or not periods.is_unique:
        raise ValueError("Normalized dataset dates must be strictly chronological and unique")
    return df


def build_normalized_dataset(
    *,
    cache_xlsx_path: Path = DEFAULT_CACHE_XLSX_PATH,
    cache_pdf_path: Path = DEFAULT_CACHE_PDF_PATH,
    output_csv_path: Path = DEFAULT_NORMALIZED_CSV_PATH,
    output_provenance_path: Path = DEFAULT_PROVENANCE_PATH,
    refresh: bool = False,
    allow_network: bool = False,
    source_url: str = OFFICIAL_SOURCE_URL,
    client: httpx.Client | None = None,
) -> ETLResult:
    """Parse cached or refreshed official ROUTPUT workbook and write CSV + provenance JSON."""
    xlsx_path, fetch_meta = fetch_or_load_workbook(
        cache_xlsx_path,
        refresh=refresh,
        allow_network=allow_network,
        source_url=source_url,
        client=client,
    )
    df, notes_meta = parse_routput_workbook(xlsx_path)

    output_csv_path.parent.mkdir(parents=True, exist_ok=True)
    csv_text = df.to_csv(index=False, float_format="%.4f")
    output_csv_path.write_text(csv_text, encoding="utf-8", newline="\n")
    csv_sha256 = sha256_file(output_csv_path)

    missing_summary = {
        col: {
            "count": int(df[col].isna().sum()),
            "dates": df.loc[df[col].isna(), "date"].tolist(),
        }
        for col in ("first", "second", "third", "most_recent")
    }
    incomplete_rows = df.loc[~df["complete_triplet"], ["date", "quarter"]].to_dict(orient="records")

    pdf_sha256 = sha256_file(cache_pdf_path) if cache_pdf_path.exists() else None
    provenance: dict[str, Any] = {
        "variable_id": "ROUTPUT",
        "series_name": "Real GNP/GDP (ROUTPUT)",
        "units": "Q/Q Growth (Annual Rate, Percentage Points)",
        "source": "Federal Reserve Bank of Philadelphia — Real-Time Data Set for Macroeconomists",
        "original_agency": "Bureau of Economic Analysis (BEA)",
        "official_landing_url": OFFICIAL_LANDING_URL,
        "official_releases_page_url": OFFICIAL_RELEASES_PAGE_URL,
        "official_source_url": source_url,
        "notes_metadata": notes_meta,
        "xlsx_sha256": fetch_meta["xlsx_sha256"],
        "xlsx_bytes": fetch_meta["xlsx_bytes"],
        "documentation_pdf_sha256": pdf_sha256,
        "normalized_csv_path": str(output_csv_path.relative_to(REPO_ROOT)).replace("\\", "/")
        if output_csv_path.is_relative_to(REPO_ROOT)
        else str(output_csv_path),
        "normalized_csv_sha256": csv_sha256,
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "total_quarters": int(len(df)),
        "complete_triplets": int(df["complete_triplet"].sum()),
        "date_range": {"start": str(df["date"].iloc[0]), "end": str(df["date"].iloc[-1])},
        "quarter_range": {"start": str(df["quarter"].iloc[0]), "end": str(df["quarter"].iloc[-1])},
        "missingness": missing_summary,
        "incomplete_triplet_quarters": incomplete_rows,
        "gnp_gdp_caveat": (
            "Prior to December 1991 (1991:Q3 and earlier), BEA headline real output in ROUTPUT "
            "measured Real GNP before switching to Real GDP in December 1991. Additionally, in "
            "early historical vintages BEA often did not produce distinct third-release revisions, "
            "so Third frequently equals Second prior to the mid-1980s."
        ),
        "missingness_caveat": (
            "Missing values reflect documented BEA/Philadelphia Fed omissions and federal "
            "government shutdowns (1995:Q4 First missing; 2003:Q3 and 2018:Q4 Second missing; "
            "2025:Q3 and 2025:Q4 First/Second/Third missing; 2026:Q3 Third not yet released as "
            "of November 25, 2026). Missing values remain NaN and are never coerced to 0.0."
        ),
    }

    output_provenance_path.parent.mkdir(parents=True, exist_ok=True)
    output_provenance_path.write_text(
        json.dumps(provenance, indent=2) + "\n",
        encoding="utf-8",
    )
    return ETLResult(
        dataframe=df,
        provenance=provenance,
        csv_path=output_csv_path,
        provenance_path=output_provenance_path,
    )


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for cache-aware ROUTPUT normalization."""
    parser = argparse.ArgumentParser(description="Build normalized ROUTPUT CSV and provenance.")
    parser.add_argument(
        "--refresh",
        action="store_true",
        help="Force download of official workbook from Philadelphia Fed.",
    )
    parser.add_argument(
        "--allow-network",
        action="store_true",
        help="Allow downloading workbook if local cache is absent.",
    )
    args = parser.parse_args(argv)
    result = build_normalized_dataset(refresh=args.refresh, allow_network=args.allow_network)
    print(
        f"Wrote {result.csv_path} ({len(result.dataframe)} quarters, "
        f"{result.provenance['complete_triplets']} complete triplets) "
        f"sha256={result.provenance['normalized_csv_sha256'][:12]}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
