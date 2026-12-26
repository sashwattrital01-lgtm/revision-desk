"""Offline FastAPI service tests: contract, metric recomputation, clean checkout, and 4xx."""

from __future__ import annotations

import math
import shutil
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from engine.api import app, create_app
from engine.eda import run_eda
from engine.etl import DATA_DIR
from engine.model import build_evaluation_artifact


def _assert_json_number(val: object) -> None:
    assert isinstance(val, (int, float)) and not isinstance(val, bool)
    assert math.isfinite(float(val))


def test_health_meta_and_evidence_endpoints() -> None:
    client = TestClient(app)

    health_resp = client.get("/health")
    assert health_resp.status_code == 200
    health = health_resp.json()
    assert health["status"] == "ok"
    assert health["scored_rows"] == 173

    meta_resp = client.get("/api/v1/meta")
    assert meta_resp.status_code == 200
    meta = meta_resp.json()
    assert meta["default_group"] == "gdp"
    assert meta["default_horizon"] == 1
    assert meta["horizons"] == [1]
    assert meta["groups"] == [{"id": "gdp", "label": "US Real GNP/GDP (ROUTPUT, Q/Q Annualized %)"}]
    assert "philadelphiafed.org" in meta["source_url"]
    assert "GNP" in meta["limitations"]
    assert "origin_date" in meta["methodology"]

    ev_resp = client.get("/api/v1/evidence")
    assert ev_resp.status_code == 200
    ev = ev_resp.json()
    assert "provenance" in ev and "eda" in ev and "evaluation" in ev
    assert ev["provenance"]["total_quarters"] == 245
    assert ev["evaluation"]["summary_default"]["n"] == 173


def test_replay_default_and_independent_metric_recomputation() -> None:
    client = TestClient(app)
    resp = client.get("/api/v1/replay")
    assert resp.status_code == 200
    data = resp.json()

    assert data["group"] == "gdp"
    assert data["horizon"] == 1
    assert data["level"] == 0.0
    assert data["bounds"] == {"start": "1980-09-30", "end": "2025-06-30"}
    assert data["control"] == {"min": -5.0, "max": 5.0, "step": 0.25, "default": 0.0}

    rows = data["rows"]
    assert len(rows) == 173
    dates = [r["date"] for r in rows]
    assert dates == sorted(dates)
    assert len(set(dates)) == len(dates)

    for r in rows:
        for field in (
            "actual",
            "second",
            "third",
            "most_recent",
            "revision",
            "forecast",
            "baseline",
            "lower",
            "upper",
        ):
            _assert_json_number(r[field])
        assert isinstance(r["flipped"], bool)
        assert r["origin_date"] < r["date"]

    # Independently recompute all summary metrics from the returned rows
    actuals = np.array([r["actual"] for r in rows])
    forecasts = np.array([r["forecast"] for r in rows])
    baselines = np.array([r["baseline"] for r in rows])
    lowers = np.array([r["lower"] for r in rows])
    uppers = np.array([r["upper"] for r in rows])
    thirds = np.array([r["third"] for r in rows])
    revisions = thirds - actuals

    summary = data["summary"]
    assert summary["n"] == len(rows)
    assert summary["mae"] == pytest.approx(np.mean(np.abs(actuals - forecasts)), abs=1e-4)
    assert summary["baseline_mae"] == pytest.approx(np.mean(np.abs(actuals - baselines)), abs=1e-4)
    assert summary["rmse"] == pytest.approx(np.sqrt(np.mean((actuals - forecasts) ** 2)), abs=1e-4)
    assert summary["baseline_rmse"] == pytest.approx(
        np.sqrt(np.mean((actuals - baselines) ** 2)), abs=1e-4
    )
    assert summary["coverage"] == pytest.approx(
        np.mean((actuals >= lowers) & (actuals <= uppers)), abs=1e-4
    )
    assert summary["flips"] == int(np.sum((actuals < 0.0) != (thirds < 0.0)))
    assert summary["mean_revision"] == pytest.approx(np.mean(revisions), abs=1e-4)
    assert summary["mean_abs_revision"] == pytest.approx(np.mean(np.abs(revisions)), abs=1e-4)
    assert summary["mae"] < summary["baseline_mae"]


def test_replay_restricted_range_and_scenario_classification() -> None:
    client = TestClient(app)
    resp = client.get(
        "/api/v1/replay",
        params={
            "group": "gdp",
            "horizon": 1,
            "start": "2007-03-31",
            "end": "2010-12-31",
            "level": 2.0,
        },
    )
    assert resp.status_code == 200
    data = resp.json()

    # Bounds always stay independent of query range filter
    assert data["bounds"] == {"start": "1980-09-30", "end": "2025-06-30"}
    assert data["level"] == 2.0

    rows = data["rows"]
    assert 0 < len(rows) < 20
    assert all("2007-03-31" <= r["date"] <= "2010-12-31" for r in rows)

    for r in rows:
        expected_flipped = (r["actual"] < 2.0) != (r["third"] < 2.0)
        assert r["flipped"] is expected_flipped
        if r["actual"] < 2.0 and r["third"] >= 2.0:
            assert r["scenario"] == "false_alarm"
        elif r["actual"] >= 2.0 and r["third"] < 2.0:
            assert r["scenario"] == "missed_warning"
        elif r["actual"] < 2.0 and r["third"] < 2.0:
            assert r["scenario"] == "confirmed_warning"
        else:
            assert r["scenario"] == "clear"

    # Recompute filtered summary independently
    actuals = np.array([r["actual"] for r in rows])
    forecasts = np.array([r["forecast"] for r in rows])
    thirds = np.array([r["third"] for r in rows])
    summary = data["summary"]
    assert summary["n"] == len(rows)
    assert summary["mae"] == pytest.approx(np.mean(np.abs(actuals - forecasts)), abs=1e-4)
    assert summary["flips"] == int(np.sum((actuals < 2.0) != (thirds < 2.0)))


@pytest.mark.parametrize(
    "params",
    [
        {"group": "cpi"},
        {"horizon": 4},
        {"start": "2020-13-01"},
        {"end": "2020:Q1"},
        {"start": "2020-06-30", "end": "2019-03-31"},
        {"start": "2099-01-01", "end": "2099-12-31"},
        {"start": "2020-01-01", "end": "2020-02-01"},
        {"level": 5.5},
        {"level": -5.5},
        {"level": "nan"},
    ],
)
def test_replay_rejects_invalid_and_empty_requests_with_4xx(params: dict[str, object]) -> None:
    client = TestClient(app)
    resp = client.get("/api/v1/replay", params=params)
    assert 400 <= resp.status_code < 500


def test_clean_checkout_without_cached_files_works(tmp_path: Path) -> None:
    """EDA, model evaluation, and API run cleanly when data/cache/ (xlsx/pdf) is absent."""
    clean_data = tmp_path / "data"
    clean_data.mkdir()
    shutil.copy2(DATA_DIR / "routput_releases.csv", clean_data / "routput_releases.csv")
    shutil.copy2(DATA_DIR / "provenance.json", clean_data / "provenance.json")

    assert not (clean_data / "cache").exists()

    run_eda(
        csv_path=clean_data / "routput_releases.csv",
        output_path=clean_data / "eda_summary.json",
    )
    build_evaluation_artifact(
        csv_path=clean_data / "routput_releases.csv",
        output_path=clean_data / "evaluation_gdp_h1.json",
    )

    offline_app = create_app(clean_data)
    client = TestClient(offline_app)

    assert client.get("/health").status_code == 200
    assert client.get("/api/v1/meta").status_code == 200
    assert client.get("/api/v1/evidence").status_code == 200
    replay = client.get("/api/v1/replay")
    assert replay.status_code == 200
    assert replay.json()["summary"]["n"] == 173
