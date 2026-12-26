"""Tests for ROUTPUT ETL, provenance, missingness preservation, and cache/retry logic."""

from __future__ import annotations

import io
import json
from pathlib import Path

import httpx
import openpyxl
import pandas as pd
import pytest

from engine.eda import compute_eda_summary
from engine.etl import (
    DEFAULT_NORMALIZED_CSV_PATH,
    DEFAULT_PROVENANCE_PATH,
    build_normalized_dataset,
    download_with_retries,
    fetch_or_load_workbook,
    load_normalized_dataset,
    parse_routput_workbook,
    quarter_to_iso_end,
    sha256_file,
)


def _make_synthetic_xlsx_bytes() -> bytes:
    """Create a minimal valid XLSX workbook matching the Philadelphia Fed DATA layout."""
    wb = openpyxl.Workbook()
    ws_notes = wb.active
    ws_notes.title = "NOTES"
    ws_notes["A1"] = "Real GNP/GDP"
    ws_notes["A2"] = "Variable ID: ROUTPUT"
    ws_notes["A9"] = "Last updated on: November 25, 2026"

    ws_data = wb.create_sheet("DATA")
    ws_data.append(["Real GNP/GDP (ROUTPUT)"])
    ws_data.append(["Q/Q Growth (Annual Rate, Percentage Points)"])
    ws_data.append(["First-Release, Second-Release, Third-Release, and Most-Recent"])
    ws_data.append([])
    ws_data.append(["Date", "First", "Second", "Third", "Most_Recent"])
    ws_data.append(["2020:Q1", 1.5, 1.4, 1.3, 1.2])
    ws_data.append(["2020:Q2", "#N/A", 0.0, 2.0, 2.5])
    ws_data.append(["2020:Q3", 0.0, 0.5, "#N/A", 0.8])

    buf = io.BytesIO()
    wb.save(buf)
    wb.close()
    return buf.getvalue()


def test_quarter_to_iso_end_valid_and_invalid() -> None:
    assert quarter_to_iso_end("1965:Q3") == "1965-09-30"
    assert quarter_to_iso_end("1995:Q4") == "1995-12-31"
    assert quarter_to_iso_end("2000:Q1") == "2000-03-31"
    assert quarter_to_iso_end("2020:Q2") == "2020-06-30"

    for bad in ("1965-Q3", "1965:Q5", "1965:Q0", "2020-03-31", ""):
        with pytest.raises(ValueError):
            quarter_to_iso_end(bad)


def test_checked_in_csv_provenance_and_missingness() -> None:
    df = load_normalized_dataset(DEFAULT_NORMALIZED_CSV_PATH)
    provenance = json.loads(DEFAULT_PROVENANCE_PATH.read_text(encoding="utf-8"))

    assert provenance["normalized_csv_sha256"] == sha256_file(DEFAULT_NORMALIZED_CSV_PATH)
    assert provenance["official_source_url"].startswith("https://www.philadelphiafed.org/")
    assert len(df) == 245
    assert df["date"].iloc[0] == "1965-09-30"
    assert df["date"].iloc[-1] == "2026-09-30"
    assert df["date"].is_monotonic_increasing
    assert df["date"].is_unique

    # Missingness must remain NaN and never be fabricated as 0.0
    indexed = df.set_index("date")
    assert pd.isna(indexed.loc["1995-12-31", "first"])
    assert pd.isna(indexed.loc["1995-12-31", "revision_1_3"])
    assert not bool(indexed.loc["1995-12-31", "complete_triplet"])

    assert pd.isna(indexed.loc["2003-09-30", "second"])
    assert pd.isna(indexed.loc["2018-12-31", "second"])
    assert pd.isna(indexed.loc["2025-09-30", "first"])
    assert pd.isna(indexed.loc["2025-12-31", "first"])
    assert pd.isna(indexed.loc["2026-09-30", "third"])

    # Genuine zeros remain 0.0
    assert indexed.loc["1967-03-31", "first"] == pytest.approx(0.0)
    assert indexed.loc["1982-09-30", "second"] == pytest.approx(0.0)

    eda = compute_eda_summary(df)
    assert eda["total_calendar_quarters"] == 245
    assert eda["complete_triplets"] == 239
    assert eda["missingness"]["first"]["count"] == 3
    assert eda["missingness"]["second"]["count"] == 4
    assert eda["missingness"]["third"]["count"] == 3


def test_download_with_retries_and_cache_awareness(tmp_path: Path) -> None:
    xlsx_bytes = _make_synthetic_xlsx_bytes()
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            return httpx.Response(503, content=b"Service unavailable")
        return httpx.Response(
            200,
            headers={
                "content-type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            },
            content=xlsx_bytes,
        )

    transport = httpx.MockTransport(handler)
    cache_xlsx = tmp_path / "cache" / "routput.xlsx"
    out_csv = tmp_path / "derived.csv"
    out_prov = tmp_path / "provenance.json"

    # Network disabled without cache raises FileNotFoundError
    with pytest.raises(FileNotFoundError):
        fetch_or_load_workbook(cache_xlsx, allow_network=False)

    with httpx.Client(transport=transport) as client:
        result = build_normalized_dataset(
            cache_xlsx_path=cache_xlsx,
            cache_pdf_path=tmp_path / "missing.pdf",
            output_csv_path=out_csv,
            output_provenance_path=out_prov,
            allow_network=True,
            client=client,
        )

    assert attempts == 3
    assert cache_xlsx.exists()
    assert len(result.dataframe) == 3

    # Cache hit succeeds offline with allow_network=False
    loaded_path, meta = fetch_or_load_workbook(cache_xlsx, allow_network=False)
    assert loaded_path == cache_xlsx
    assert meta["cache_hit"] is True

    parsed, _ = parse_routput_workbook(cache_xlsx)
    by_date = parsed.set_index("date")
    assert pd.isna(by_date.loc["2020-06-30", "first"])
    assert by_date.loc["2020-06-30", "second"] == pytest.approx(0.0)
    assert by_date.loc["2020-09-30", "first"] == pytest.approx(0.0)
    assert pd.isna(by_date.loc["2020-09-30", "third"])


def test_download_rejects_html_payload() -> None:
    def html_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "text/html; charset=utf-8"},
            content=b"<html><body>Not an xlsx file</body></html>" * 20,
        )

    with httpx.Client(transport=httpx.MockTransport(html_handler)) as client:
        with pytest.raises(RuntimeError, match="Failed to download"):
            download_with_retries(
                "https://example.com/routput.xlsx",
                client=client,
                max_retries=2,
                backoff_seconds=0.0,
            )
