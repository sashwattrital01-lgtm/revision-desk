"""Exploratory data analysis for Philadelphia Fed ROUTPUT first/second/third releases."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from engine.etl import DATA_DIR, DEFAULT_NORMALIZED_CSV_PATH, load_normalized_dataset

DEFAULT_EDA_OUTPUT_PATH = DATA_DIR / "eda_summary.json"
GDP_SWITCH_DATE = "1991-12-31"  # BEA switched headline output from GNP to GDP in Dec 1991 (1991:Q4)


def _series_stats(series: pd.Series) -> dict[str, Any]:
    """Compute distribution summary statistics for a numeric series without filling NaNs."""
    clean = series.dropna().astype(float)
    n = int(len(clean))
    missing = int(series.isna().sum())
    if n == 0:
        return {"n": 0, "missing": missing}
    values = clean.to_numpy()
    q10, q25, q50, q75, q90 = np.quantile(values, [0.10, 0.25, 0.50, 0.75, 0.90])
    return {
        "n": n,
        "missing": missing,
        "mean": round(float(np.mean(values)), 4),
        "std": round(float(np.std(values, ddof=1)) if n > 1 else 0.0, 4),
        "min": round(float(np.min(values)), 4),
        "p10": round(float(q10), 4),
        "q25": round(float(q25), 4),
        "median": round(float(q50), 4),
        "q75": round(float(q75), 4),
        "p90": round(float(q90), 4),
        "max": round(float(np.max(values)), 4),
        "iqr": round(float(q75 - q25), 4),
        "mean_abs": round(float(np.mean(np.abs(values))), 4),
    }


def compute_eda_summary(df: pd.DataFrame) -> dict[str, Any]:
    """Run distribution, missingness, revision, and era analyses on normalized ROUTPUT data."""
    complete = df[df["complete_triplet"]].copy()
    gnp_era = complete[complete["date"] < GDP_SWITCH_DATE]
    gdp_era = complete[complete["date"] >= GDP_SWITCH_DATE]

    # Exact-equality rate between second and third release highlights pre-1980s convention
    early_equal_rate = (
        float((gnp_era["second"] == gnp_era["third"]).mean()) if len(gnp_era) else 0.0
    )
    modern_equal_rate = (
        float((gdp_era["second"] == gdp_era["third"]).mean()) if len(gdp_era) else 0.0
    )

    threshold_crossings: dict[str, dict[str, Any]] = {}
    for thr in (-1.0, 0.0, 1.0, 2.0, 3.0):
        flips_1_3 = int(((complete["first"] < thr) != (complete["third"] < thr)).sum())
        flips_1_mr = int(((complete["first"] < thr) != (complete["most_recent"] < thr)).sum())
        threshold_crossings[f"{thr:.1f}"] = {
            "threshold": thr,
            "first_vs_third_flips": flips_1_3,
            "first_vs_most_recent_flips": flips_1_mr,
        }

    # Largest revisions and extreme quarterly shocks
    rev_sorted = complete.assign(abs_rev_1_3=complete["revision_1_3"].abs()).sort_values(
        "abs_rev_1_3", ascending=False
    )
    largest_revisions = [
        {
            "date": str(row["date"]),
            "quarter": str(row["quarter"]),
            "first": round(float(row["first"]), 4),
            "third": round(float(row["third"]), 4),
            "revision_1_3": round(float(row["revision_1_3"]), 4),
        }
        for _, row in rev_sorted.head(5).iterrows()
    ]

    missing_details = {
        col: {
            "count": int(df[col].isna().sum()),
            "missing_dates": df.loc[df[col].isna(), "date"].astype(str).tolist(),
        }
        for col in ("first", "second", "third", "most_recent")
    }

    non_zero_check = {
        "zero_first_dates": df.loc[df["first"] == 0.0, "date"].astype(str).tolist(),
        "zero_second_dates": df.loc[df["second"] == 0.0, "date"].astype(str).tolist(),
    }

    return {
        "total_calendar_quarters": int(len(df)),
        "complete_triplets": int(len(complete)),
        "incomplete_triplets": int(len(df) - len(complete)),
        "date_range": {"start": str(df["date"].iloc[0]), "end": str(df["date"].iloc[-1])},
        "missingness": missing_details,
        "genuine_zero_values": non_zero_check,
        "distributions": {
            "first": _series_stats(df["first"]),
            "second": _series_stats(df["second"]),
            "third": _series_stats(df["third"]),
            "most_recent": _series_stats(df["most_recent"]),
            "revision_1_2": _series_stats(df["revision_1_2"]),
            "revision_1_3": _series_stats(df["revision_1_3"]),
            "revision_2_3": _series_stats(df["revision_2_3"]),
            "revision_1_most_recent": _series_stats(df["revision_1_most_recent"]),
        },
        "era_comparison": {
            "gnp_era_pre_1991_q4": {
                "n": int(len(gnp_era)),
                "date_range": {
                    "start": str(gnp_era["date"].iloc[0]),
                    "end": str(gnp_era["date"].iloc[-1]),
                },
                "first_mean": round(float(gnp_era["first"].mean()), 4),
                "revision_1_3_mean": round(float(gnp_era["revision_1_3"].mean()), 4),
                "revision_1_3_mae": round(float(gnp_era["revision_1_3"].abs().mean()), 4),
                "second_equals_third_fraction": round(early_equal_rate, 4),
            },
            "gdp_era_from_1991_q4": {
                "n": int(len(gdp_era)),
                "date_range": {
                    "start": str(gdp_era["date"].iloc[0]),
                    "end": str(gdp_era["date"].iloc[-1]),
                },
                "first_mean": round(float(gdp_era["first"].mean()), 4),
                "revision_1_3_mean": round(float(gdp_era["revision_1_3"].mean()), 4),
                "revision_1_3_mae": round(float(gdp_era["revision_1_3"].abs().mean()), 4),
                "second_equals_third_fraction": round(modern_equal_rate, 4),
            },
        },
        "threshold_crossings": threshold_crossings,
        "largest_revisions_1_to_3": largest_revisions,
    }


def run_eda(
    csv_path: Path = DEFAULT_NORMALIZED_CSV_PATH,
    output_path: Path = DEFAULT_EDA_OUTPUT_PATH,
) -> dict[str, Any]:
    """Load normalized dataset, compute EDA summary, and persist JSON artifact."""
    df = load_normalized_dataset(csv_path)
    summary = compute_eda_summary(df)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary


def main() -> int:
    """CLI entrypoint for runnable EDA."""
    parser = argparse.ArgumentParser(description="Run EDA on normalized ROUTPUT dataset.")
    parser.add_argument("--input", type=Path, default=DEFAULT_NORMALIZED_CSV_PATH)
    parser.add_argument("--output", type=Path, default=DEFAULT_EDA_OUTPUT_PATH)
    args = parser.parse_args()
    summary = run_eda(csv_path=args.input, output_path=args.output)
    rev = summary["distributions"]["revision_1_3"]
    print(
        f"EDA complete: {summary['total_calendar_quarters']} quarters, "
        f"{summary['complete_triplets']} complete triplets, "
        f"rev(3-1) mean={rev['mean']} mae={rev['mean_abs']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
