"""Causal expanding-window lag-only Ridge forecast and empirical interval engine."""

from __future__ import annotations

import argparse
import json
import math
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from engine.etl import (
    DATA_DIR,
    DEFAULT_NORMALIZED_CSV_PATH,
    load_normalized_dataset,
    quarter_to_iso_end,
)

DEFAULT_EVALUATION_PATH = DATA_DIR / "evaluation_gdp_h1.json"
DEFAULT_LEVEL_CONTROL = {"min": -5.0, "max": 5.0, "step": 0.25, "default": 0.0}
GDP_SWITCH_DATE = "1991-12-31"


@dataclass(frozen=True)
class ModelConfig:
    """Configuration for the causal expanding-window AR-Ridge release forecaster."""

    lags: int = 4
    alpha: float = 10.0
    min_train_samples: int = 40
    min_residual_samples: int = 16
    band_lower_q: float = 0.10
    band_upper_q: float = 0.90


@dataclass(frozen=True)
class EvaluationResult:
    """Deterministic scored replay rows, exclusions, and overall evidence summary."""

    config: ModelConfig
    rows: list[dict[str, Any]]
    excluded: list[dict[str, Any]]
    bounds: dict[str, str]
    summary_default: dict[str, Any]
    era_metrics: dict[str, Any]


def classify_scenario(first: float, third: float, level: float) -> tuple[bool, str]:
    """Classify threshold crossing between first and third releases relative to ``level``."""
    first_below = first < level
    third_below = third < level
    if first_below and not third_below:
        return True, "false_alarm"
    if not first_below and third_below:
        return True, "missed_warning"
    if first_below and third_below:
        return False, "confirmed_warning"
    return False, "clear"


def apply_level_to_rows(rows: list[dict[str, Any]], level: float) -> list[dict[str, Any]]:
    """Return row copies annotated with ``flipped`` and ``scenario`` for ``level``."""
    annotated: list[dict[str, Any]] = []
    for row in rows:
        flipped, scenario = classify_scenario(row["actual"], row["third"], level)
        annotated.append({**row, "flipped": flipped, "scenario": scenario})
    return annotated


def compute_summary(rows: list[dict[str, Any]], level: float) -> dict[str, Any]:
    """Compute forecast, baseline, interval coverage, and revision metrics for ``rows``."""
    if not rows:
        raise ValueError("Cannot compute summary over an empty row selection")
    n = len(rows)
    actuals = np.array([row["actual"] for row in rows], dtype=float)
    forecasts = np.array([row["forecast"] for row in rows], dtype=float)
    baselines = np.array([row["baseline"] for row in rows], dtype=float)
    lowers = np.array([row["lower"] for row in rows], dtype=float)
    uppers = np.array([row["upper"] for row in rows], dtype=float)
    revisions = np.array([row["revision"] for row in rows], dtype=float)
    thirds = np.array([row["third"] for row in rows], dtype=float)

    errors = actuals - forecasts
    base_errors = actuals - baselines
    covered = (actuals >= lowers) & (actuals <= uppers)

    first_below = actuals < level
    third_below = thirds < level
    flips = int(np.sum(first_below != third_below))
    false_alarms = int(np.sum(first_below & (~third_below)))
    missed_warnings = int(np.sum((~first_below) & third_below))
    confirmed_warnings = int(np.sum(first_below & third_below))

    return {
        "n": int(n),
        "mae": round(float(np.mean(np.abs(errors))), 4),
        "baseline_mae": round(float(np.mean(np.abs(base_errors))), 4),
        "rmse": round(float(np.sqrt(np.mean(errors**2))), 4),
        "baseline_rmse": round(float(np.sqrt(np.mean(base_errors**2))), 4),
        "coverage": round(float(np.mean(covered)), 4),
        "flips": flips,
        "false_alarms": false_alarms,
        "missed_warnings": missed_warnings,
        "confirmed_warnings": confirmed_warnings,
        "mean_revision": round(float(np.mean(revisions)), 4),
        "mean_abs_revision": round(float(np.mean(np.abs(revisions))), 4),
    }


def _fit_predict_ridge(
    x_train: np.ndarray,
    y_train: np.ndarray,
    x_test: np.ndarray,
    alpha: float,
) -> float:
    """Fit standardized Ridge regression with unpenalized intercept and predict one point."""
    mean_x = x_train.mean(axis=0)
    std_x = x_train.std(axis=0, ddof=0)
    std_x = np.where(std_x == 0.0, 1.0, std_x)

    x_train_std = (x_train - mean_x) / std_x
    x_test_std = (x_test - mean_x) / std_x

    mean_y = float(y_train.mean())
    y_centered = y_train - mean_y

    n_features = x_train_std.shape[1]
    gram = x_train_std.T @ x_train_std + alpha * np.eye(n_features, dtype=float)
    weights = np.linalg.solve(gram, x_train_std.T @ y_centered)
    prediction = mean_y + float(x_test_std @ weights)
    if not math.isfinite(prediction):
        raise ValueError("Non-finite prediction produced by Ridge solver")
    return prediction


def _prepare_calendar_frame(df: pd.DataFrame) -> pd.DataFrame:
    """Reindex dataset onto a complete quarterly calendar without collapsing missing quarters."""
    work = df.copy()
    periods = pd.PeriodIndex(
        work["quarter"].astype(str).str.replace(":", "", regex=False), freq="Q"
    )
    if not periods.is_unique or not periods.is_monotonic_increasing:
        raise ValueError("Input dataframe must have unique chronological quarters")
    work["period"] = periods
    work = work.set_index("period").sort_index()
    full_range = pd.period_range(work.index.min(), work.index.max(), freq="Q")
    work = work.reindex(full_range)
    # Restore canonical quarter/date strings on any inserted calendar rows
    for period in work.index:
        q_label = f"{period.year:04d}:Q{period.quarter}"
        work.loc[period, "quarter"] = q_label
        work.loc[period, "date"] = quarter_to_iso_end(q_label)
    return work


def evaluate_expanding_forecast(
    df: pd.DataFrame,
    config: ModelConfig = ModelConfig(),
) -> EvaluationResult:
    """Run strictly causal expanding-window Ridge forecast of first-release GDP growth.

    Information cutoff:
        For target quarter ``t``, only strictly earlier quarters ``j < t`` are eligible for
        training and out-of-sample residual quantile estimation. Features are strictly
        calendar-lagged first releases ``first[t-1], ..., first[t-p]`` where ``origin_date``
        is the ISO quarter-end of ``t - 1``. Neither current ``first[t]`` nor any later
        releases (``second``, ``third``, ``most_recent``) enter the feature matrix.
    """
    if config.lags < 1:
        raise ValueError("config.lags must be >= 1")
    if config.alpha < 0:
        raise ValueError("config.alpha must be >= 0")

    cal = _prepare_calendar_frame(df)
    lag_frame = pd.concat(
        [cal["first"].shift(k).rename(f"lag_{k}") for k in range(1, config.lags + 1)],
        axis=1,
    )

    valid_lags = lag_frame.notna().all(axis=1)
    complete_triplet = cal[["first", "second", "third"]].notna().all(axis=1)
    eligible = complete_triplet & valid_lags

    rows: list[dict[str, Any]] = []
    excluded: list[dict[str, Any]] = []
    oos_errors: list[float] = []

    for pos, period in enumerate(cal.index):
        iso_date = str(cal.loc[period, "date"])
        quarter_label = str(cal.loc[period, "quarter"])
        origin_period = period - 1
        origin_quarter = f"{origin_period.year:04d}:Q{origin_period.quarter}"
        origin_date = quarter_to_iso_end(origin_quarter)

        if not bool(complete_triplet.loc[period]):
            excluded.append(
                {
                    "date": iso_date,
                    "quarter": quarter_label,
                    "reason": "missing_vintage_triplet",
                }
            )
            continue

        if not bool(valid_lags.loc[period]):
            excluded.append(
                {
                    "date": iso_date,
                    "quarter": quarter_label,
                    "reason": "missing_required_calendar_lag",
                }
            )
            continue

        # Strictly earlier observations j < t only (pos slice excludes current and future)
        prior_mask = eligible.iloc[:pos]
        prior_indices = cal.index[:pos][prior_mask]
        if len(prior_indices) < config.min_train_samples:
            excluded.append(
                {
                    "date": iso_date,
                    "quarter": quarter_label,
                    "reason": "warmup_training",
                }
            )
            continue

        x_train = lag_frame.loc[prior_indices].to_numpy(dtype=float)
        y_train = cal.loc[prior_indices, "first"].to_numpy(dtype=float)
        x_test = lag_frame.loc[period].to_numpy(dtype=float)

        forecast = _fit_predict_ridge(x_train, y_train, x_test, config.alpha)
        baseline = float(x_test[0])  # persistence: first[t-1]
        actual = float(cal.loc[period, "first"])
        second = float(cal.loc[period, "second"])
        third = float(cal.loc[period, "third"])
        most_recent = float(cal.loc[period, "most_recent"])

        if len(oos_errors) >= config.min_residual_samples:
            # Empirical prediction interval uses strictly earlier out-of-sample residuals only
            q_low = float(np.quantile(oos_errors, config.band_lower_q))
            q_high = float(np.quantile(oos_errors, config.band_upper_q))
            lower = forecast + q_low
            upper = forecast + q_high
            flipped, scenario = classify_scenario(actual, third, DEFAULT_LEVEL_CONTROL["default"])
            rows.append(
                {
                    "date": iso_date,
                    "quarter": quarter_label,
                    "origin_date": origin_date,
                    "latest_input_quarter": origin_quarter,
                    "actual": round(actual, 4),
                    "second": round(second, 4),
                    "third": round(third, 4),
                    "most_recent": round(most_recent, 4),
                    "revision": round(third - actual, 4),
                    "forecast": round(forecast, 4),
                    "baseline": round(baseline, 4),
                    "lower": round(lower, 4),
                    "upper": round(upper, 4),
                    "in_band": bool(round(lower, 4) <= round(actual, 4) <= round(upper, 4)),
                    "flipped": flipped,
                    "scenario": scenario,
                }
            )
        else:
            excluded.append(
                {
                    "date": iso_date,
                    "quarter": quarter_label,
                    "reason": "warmup_residual_calibration",
                }
            )

        # Record out-of-sample error AFTER scoring/forecasting quarter t
        oos_errors.append(actual - forecast)

    if not rows:
        raise ValueError("No scored out-of-sample rows produced; check dataset length and config")

    bounds = {"start": rows[0]["date"], "end": rows[-1]["date"]}
    summary_default = compute_summary(rows, DEFAULT_LEVEL_CONTROL["default"])

    gnp_rows = [r for r in rows if r["date"] < GDP_SWITCH_DATE]
    gdp_rows = [r for r in rows if r["date"] >= GDP_SWITCH_DATE]
    era_metrics = {
        "gnp_era_pre_1991_q4": compute_summary(gnp_rows, DEFAULT_LEVEL_CONTROL["default"])
        if gnp_rows
        else None,
        "gdp_era_from_1991_q4": compute_summary(gdp_rows, DEFAULT_LEVEL_CONTROL["default"])
        if gdp_rows
        else None,
    }

    return EvaluationResult(
        config=config,
        rows=rows,
        excluded=excluded,
        bounds=bounds,
        summary_default=summary_default,
        era_metrics=era_metrics,
    )


def build_evaluation_artifact(
    csv_path: Path = DEFAULT_NORMALIZED_CSV_PATH,
    output_path: Path = DEFAULT_EVALUATION_PATH,
    config: ModelConfig = ModelConfig(),
) -> dict[str, Any]:
    """Run expanding evaluation on checked-in normalized CSV and write JSON artifact."""
    df = load_normalized_dataset(csv_path)
    result = evaluate_expanding_forecast(df, config=config)
    payload: dict[str, Any] = {
        "group": "gdp",
        "horizon": 1,
        "control": DEFAULT_LEVEL_CONTROL,
        "config": asdict(result.config),
        "bounds": result.bounds,
        "summary_default": result.summary_default,
        "era_metrics": result.era_metrics,
        "excluded_counts": {
            reason: sum(1 for item in result.excluded if item["reason"] == reason)
            for reason in (
                "missing_vintage_triplet",
                "missing_required_calendar_lag",
                "warmup_training",
                "warmup_residual_calibration",
            )
        },
        "excluded": result.excluded,
        "rows": result.rows,
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return payload


def main() -> int:
    """CLI entrypoint for offline expanding-window model evaluation."""
    parser = argparse.ArgumentParser(description="Run expanding lag-only ROUTPUT evaluation.")
    parser.add_argument("--input", type=Path, default=DEFAULT_NORMALIZED_CSV_PATH)
    parser.add_argument("--output", type=Path, default=DEFAULT_EVALUATION_PATH)
    args = parser.parse_args()
    artifact = build_evaluation_artifact(csv_path=args.input, output_path=args.output)
    s = artifact["summary_default"]
    print(
        f"Evaluation complete: n={s['n']} "
        f"({artifact['bounds']['start']}..{artifact['bounds']['end']}), "
        f"MAE={s['mae']} vs baseline={s['baseline_mae']}, coverage={s['coverage']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
