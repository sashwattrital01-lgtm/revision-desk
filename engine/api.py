"""Offline FastAPI service for Revision Desk release replay, scenarios, and evidence."""

from __future__ import annotations

import json
import math
import re
from datetime import date
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query

from engine.eda import DEFAULT_EDA_OUTPUT_PATH
from engine.etl import DATA_DIR, DEFAULT_PROVENANCE_PATH, OFFICIAL_LANDING_URL
from engine.model import (
    DEFAULT_EVALUATION_PATH,
    DEFAULT_LEVEL_CONTROL,
    apply_level_to_rows,
    compute_summary,
)

_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _parse_iso_date(raw: str, param_name: str) -> str:
    """Validate strict ``YYYY-MM-DD`` calendar date strings."""
    if not _ISO_DATE_RE.match(raw):
        raise HTTPException(
            status_code=400,
            detail=f"Invalid {param_name} date {raw!r}; expected ISO YYYY-MM-DD.",
        )
    try:
        date.fromisoformat(raw)
    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid {param_name} calendar date {raw!r}: {exc}",
        ) from exc
    return raw


def _load_json_artifact(path: Path) -> dict[str, Any]:
    """Load a required checked-in JSON artifact."""
    if not path.exists():
        raise FileNotFoundError(f"Required offline artifact missing: {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def create_app(data_dir: Path = DATA_DIR) -> FastAPI:
    """Build the FastAPI application backed strictly by checked-in offline artifacts."""
    provenance_path = (
        DEFAULT_PROVENANCE_PATH if data_dir == DATA_DIR else data_dir / "provenance.json"
    )
    eda_path = DEFAULT_EDA_OUTPUT_PATH if data_dir == DATA_DIR else data_dir / "eda_summary.json"
    eval_path = (
        DEFAULT_EVALUATION_PATH if data_dir == DATA_DIR else data_dir / "evaluation_gdp_h1.json"
    )

    provenance = _load_json_artifact(provenance_path)
    eda = _load_json_artifact(eda_path)
    evaluation = _load_json_artifact(eval_path)

    all_rows: list[dict[str, Any]] = evaluation["rows"]
    bounds: dict[str, str] = evaluation["bounds"]
    control: dict[str, float] = evaluation.get("control", DEFAULT_LEVEL_CONTROL)

    app = FastAPI(
        title="Revision Desk API",
        version="0.1.0",
        description=(
            "Offline replay and scenario service for Philadelphia Fed RTDSM ROUTPUT "
            "first/second/third real GNP/GDP releases and causal lag-only forecasts."
        ),
    )

    @app.get("/health")
    def health() -> dict[str, Any]:
        """Return service health and loaded offline artifact counts."""
        return {
            "status": "ok",
            "dataset_quarters": provenance["total_quarters"],
            "complete_triplets": provenance["complete_triplets"],
            "scored_rows": len(all_rows),
            "bounds": bounds,
        }

    @app.get("/api/v1/meta")
    def meta() -> dict[str, Any]:
        """Return dataset groups, horizons, provenance, methodology, and limitations."""
        return {
            "groups": [
                {
                    "id": "gdp",
                    "label": "US Real GNP/GDP (ROUTPUT, Q/Q Annualized %)",
                }
            ],
            "horizons": [1],
            "default_group": "gdp",
            "default_horizon": 1,
            "source": provenance["source"],
            "source_url": OFFICIAL_LANDING_URL,
            "methodology": (
                "1-quarter-ahead expanding-window Ridge regression (L2 alpha=10.0 on "
                "within-window standardized calendar lags first[t-1..t-4]) predicting BEA "
                "first-release Q/Q annualized real GNP/GDP growth versus actual persistence "
                "baseline first[t-1]. Forecast origin_date is the ISO quarter-end of the latest "
                "input quarter t-1 (whose advance release is published roughly one month after "
                "t-1 ends and three months before first[t]). Empirical 80% prediction bands "
                "(10th and 90th quantiles) are calibrated strictly from earlier out-of-sample "
                "forecast errors after 40 training quarters and 16 calibration residuals. "
                "Calendar gaps are never collapsed; rows missing any (first, second, third) "
                "triplet or required calendar lag are excluded."
            ),
            "limitations": (
                f"{provenance['gnp_gdp_caveat']} {provenance['missingness_caveat']} "
                "Pandemic-era shocks (2020:Q2 -32.904%, 2020:Q3 +33.083%) widen empirical "
                "residual bands afterward. Because intra-quarter monthly release calendars are "
                "not included, the model is strictly lag-only and excludes intra-quarter nowcasts."
            ),
        }

    @app.get("/api/v1/replay")
    def replay(
        group: str = Query(default="gdp"),
        horizon: int = Query(default=1),
        start: str | None = Query(default=None),
        end: str | None = Query(default=None),
        level: float = Query(default=0.0),
    ) -> dict[str, Any]:
        """Return chronological replay rows and scenario summary for the selected slice."""
        if group != "gdp":
            raise HTTPException(
                status_code=400,
                detail=f"Unsupported group {group!r}; supported groups: ['gdp'].",
            )
        if horizon != 1:
            raise HTTPException(
                status_code=400,
                detail=f"Unsupported horizon {horizon}; supported horizons: [1].",
            )
        if not math.isfinite(level) or level < control["min"] or level > control["max"]:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Level {level!r} must be a finite number within "
                    f"[{control['min']}, {control['max']}]."
                ),
            )

        start_iso = _parse_iso_date(start, "start") if start is not None else bounds["start"]
        end_iso = _parse_iso_date(end, "end") if end is not None else bounds["end"]
        if start_iso > end_iso:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid date range: start ({start_iso}) is after end ({end_iso}).",
            )

        selected = [row for row in all_rows if start_iso <= row["date"] <= end_iso]
        if not selected:
            raise HTTPException(
                status_code=400,
                detail=f"No replay observations found in inclusive range {start_iso}..{end_iso}.",
            )

        annotated_rows = apply_level_to_rows(selected, float(level))
        summary = compute_summary(annotated_rows, float(level))
        return {
            "group": group,
            "horizon": horizon,
            "level": float(level),
            "bounds": bounds,
            "control": control,
            "rows": annotated_rows,
            "summary": summary,
        }

    @app.get("/api/v1/evidence")
    def evidence() -> dict[str, Any]:
        """Return source provenance, exploratory findings, and out-of-sample evaluation evidence."""
        return {
            "provenance": provenance,
            "eda": eda,
            "evaluation": {
                "group": evaluation["group"],
                "horizon": evaluation["horizon"],
                "config": evaluation["config"],
                "bounds": bounds,
                "summary_default": evaluation["summary_default"],
                "era_metrics": evaluation["era_metrics"],
                "excluded_counts": evaluation["excluded_counts"],
                "excluded": evaluation["excluded"],
            },
        }

    return app


app = create_app()
