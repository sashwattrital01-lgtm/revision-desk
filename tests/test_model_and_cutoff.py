"""Tests for causal cutoff, calendar alignment, baseline distinctness, and artifact parity."""

from __future__ import annotations

import json

import pandas as pd
import pytest

from engine.etl import DEFAULT_NORMALIZED_CSV_PATH, load_normalized_dataset
from engine.model import (
    DEFAULT_EVALUATION_PATH,
    ModelConfig,
    evaluate_expanding_forecast,
)


def test_future_perturbation_and_later_release_isolation() -> None:
    """Perturbing future quarters or non-first releases must never change earlier forecasts."""
    base_df = load_normalized_dataset(DEFAULT_NORMALIZED_CSV_PATH)
    base_res = evaluate_expanding_forecast(base_df)

    cutoff_date = "2010-12-31"
    perturbed = base_df.copy()

    # Wildly perturb ALL releases strictly after cutoff_date
    after_mask = perturbed["date"] > cutoff_date
    perturbed.loc[after_mask, "first"] = 42.0
    perturbed.loc[after_mask, "second"] = -35.0
    perturbed.loc[after_mask, "third"] = 19.0
    perturbed.loc[after_mask, "most_recent"] = -99.0

    # Also perturb later revisions (second, third, most_recent) ON and BEFORE cutoff_date
    # Note: keep completeness intact so the exact same rows stay eligible.
    upto_mask = perturbed["date"] <= cutoff_date
    perturbed.loc[upto_mask, "most_recent"] = perturbed.loc[upto_mask, "most_recent"] + 25.0
    perturbed.loc[perturbed["date"] == cutoff_date, "second"] = 88.0
    perturbed.loc[perturbed["date"] == cutoff_date, "third"] = -77.0

    pert_res = evaluate_expanding_forecast(perturbed)

    base_upto = [r for r in base_res.rows if r["date"] <= cutoff_date]
    pert_upto = [r for r in pert_res.rows if r["date"] <= cutoff_date]
    assert len(base_upto) == len(pert_upto) > 100

    for b_row, p_row in zip(base_upto, pert_upto, strict=True):
        assert b_row["date"] == p_row["date"]
        assert b_row["origin_date"] == p_row["origin_date"]
        assert b_row["forecast"] == p_row["forecast"]
        assert b_row["baseline"] == p_row["baseline"]
        assert b_row["lower"] == p_row["lower"]
        assert b_row["upper"] == p_row["upper"]


def test_calendar_lags_never_collapse_across_missing_quarters() -> None:
    """Missing quarters (1995:Q4, 2003:Q3, 2018:Q4, 2025:Q3-Q4) must not collapse time."""
    df = load_normalized_dataset(DEFAULT_NORMALIZED_CSV_PATH)
    res = evaluate_expanding_forecast(df)
    row_dates = {r["date"] for r in res.rows}
    excluded_by_date = {e["date"]: e["reason"] for e in res.excluded}

    # 1995:Q4 missing First -> 1995:Q4 excluded for triplet, 1996:Q1..Q4 excluded for lags
    assert excluded_by_date["1995-12-31"] == "missing_vintage_triplet"
    for q_date in ("1996-03-31", "1996-06-30", "1996-09-30", "1996-12-31"):
        assert q_date not in row_dates
        assert excluded_by_date[q_date] == "missing_required_calendar_lag"

    # 1997:Q1 is first quarter back with all 4 lags (1996:Q4..1996:Q1)
    first_1997 = next(r for r in res.rows if r["date"] == "1997-03-31")
    raw_by_date = df.set_index("date")
    assert first_1997["origin_date"] == "1996-12-31"
    assert first_1997["baseline"] == pytest.approx(float(raw_by_date.loc["1996-12-31", "first"]))

    # 2003:Q3 and 2018:Q4 missing Second -> excluded as targets
    assert excluded_by_date["2003-09-30"] == "missing_vintage_triplet"
    assert excluded_by_date["2018-12-31"] == "missing_vintage_triplet"

    # 2025:Q3-Q4 missing all, 2026:Q1-Q2 missing lags, 2026:Q3 missing Third
    assert excluded_by_date["2025-09-30"] == "missing_vintage_triplet"
    assert excluded_by_date["2025-12-31"] == "missing_vintage_triplet"
    assert excluded_by_date["2026-03-31"] == "missing_required_calendar_lag"
    assert excluded_by_date["2026-06-30"] == "missing_required_calendar_lag"
    assert excluded_by_date["2026-09-30"] == "missing_vintage_triplet"


def test_calendar_gap_in_input_dataframe_is_not_collapsed() -> None:
    """Even if a quarter row is omitted from the table, calendar lag shifting must insert NaN."""
    df = load_normalized_dataset(DEFAULT_NORMALIZED_CSV_PATH)
    dropped = df[df["date"] != "2015-03-31"].reset_index(drop=True)
    res = evaluate_expanding_forecast(dropped, config=ModelConfig())
    excluded_by_date = {e["date"]: e["reason"] for e in res.excluded}
    assert excluded_by_date["2015-03-31"] == "missing_vintage_triplet"
    for downstream in ("2015-06-30", "2015-09-30", "2015-12-31", "2016-03-31"):
        assert excluded_by_date[downstream] == "missing_required_calendar_lag"


def test_baseline_distinct_from_forecast_and_artifact_matches_recomputation() -> None:
    df = load_normalized_dataset(DEFAULT_NORMALIZED_CSV_PATH)
    res = evaluate_expanding_forecast(df)
    artifact = json.loads(DEFAULT_EVALUATION_PATH.read_text(encoding="utf-8"))

    assert res.rows == artifact["rows"]
    assert res.summary_default == artifact["summary_default"]
    assert res.bounds == artifact["bounds"]

    # Verify persistence baseline matches lagged first release and differs from Ridge forecast
    raw_by_date = df.set_index("date")
    forecasts = pd.Series([r["forecast"] for r in res.rows])
    baselines = pd.Series([r["baseline"] for r in res.rows])
    assert (forecasts != baselines).all()
    for row in res.rows:
        assert row["lower"] < row["upper"]
        assert row["baseline"] == pytest.approx(float(raw_by_date.loc[row["origin_date"], "first"]))
        assert row["revision"] == pytest.approx(row["third"] - row["actual"], abs=1e-4)
