# Revision Desk architecture

```mermaid
flowchart LR
    S[Public source] --> C[Validated local cache]
    C --> N[Normalized dated observations]
    N --> A[Exploratory analysis]
    N --> M[Chronological forecast evaluation]
    M --> D[Offline artifacts]
    D --> F[FastAPI replay and scenarios]
    F --> W[Interactive web client]
    W --> X[CSV and PDF]
```

Source ingestion must use timeouts, retries, caching and integrity checks. Record dates, units, coverage, original URLs, digests, missing data and exclusions. Raw caches, credentials, environments and large artifacts stay out of Git. Provide runnable EDA with distribution and missingness checks, deterministic out-of-sample scoring and baseline. Training and calibration use earlier observations only. Score on the same dates and label assumptions and revised series. Test invalid input, data invariants, model performance calculations, information cutoff and real API responses. Keep test fixtures out of production.

## Methods and reproducibility

### 1. Source ingestion & provenance (`engine/etl.py`)
- **Official source:** Philadelphia Fed Real-Time Data Set for Macroeconomists (`ROUTPUT`), direct workbook `https://www.philadelphiafed.org/-/media/FRBP/Assets/Surveys-And-Data/real-time-data/data-files/xlsx/routput_first_second_third.xlsx` (last updated November 25, 2026; raw XLSX SHA-256 `0e93ba6e1d72960bfbe58392f457e6612a06546069527b60838ee31639cf4c92`, 16,469 bytes; documentation PDF SHA-256 `306460c8403545c57761e2c88d0957b2e78ae42bb5187bd20d4cf8d388b1be7f`).
- **Cache & network policy:** Local raw files in `data/cache/` stay gitignored. `fetch_or_load_workbook` uses cached `.xlsx` when present, downloads with timeouts (`20s`), exponential backoff retries (`max_retries=3`), ZIP/XLSX signature checks, and atomic file replacement when `--refresh --allow-network` is requested.
- **Normalization:** Worksheet `DATA` (`YYYY:Qn`, `First`, `Second`, `Third`, `Most_Recent`) is mapped to ISO quarter-end dates (`1965-09-30` .. `2026-09-30`, 245 contiguous quarters) in `data/routput_releases.csv` with SHA-256 recorded in `data/provenance.json`. `#N/A` cells remain `NaN`/empty (never mapped to `0.0`), while genuine zeros (`1967-03-31` First `0.0`, `1982-09-30` Second `0.0`) are preserved.

### 2. Exploratory analysis (`engine/eda.py`)
- Operates strictly on `data/routput_releases.csv` (clean-checkout safe without `data/cache/`) and writes `data/eda_summary.json`.
- Checks missingness counts and exact dates (`first`: 3, `second`: 4, `third`: 3, `most_recent`: 0), genuine zero dates, distribution quantiles/spreads across vintages and revisions, pre-1991:Q4 Real GNP vs post-1991:Q4 Real GDP regime differences, and threshold-crossing frequencies.

### 3. Causal expanding-window evaluation (`engine/model.py`)
- **Calendar grid preservation:** Input rows are reindexed onto `pd.period_range(min, max, freq="Q")` before shifting so missing quarters never collapse calendar lag offsets.
- **Information cutoff & features:** Target `y[t] = first[t]`. Features are strictly lagged first releases `X[t] = [first[t-1], first[t-2], first[t-3], first[t-4]]`, with `origin_date` equal to the ISO quarter-end of `t-1` (latest predictable input quarter, published ~1 month into quarter `t`). Neither `second`, `third`, `most_recent`, nor any `j >= t` observation enters training or standardization.
- **Model vs baseline:** Within-window standardized Ridge regression (`alpha=10.0`, unpenalized target mean intercept) fitted on all strictly earlier complete-triplet, complete-lag quarters (`j < t`, requiring `min_train_samples=40`), compared against actual persistence `baseline = first[t-1]`.
- **Empirical 80% intervals:** `lower = forecast + q_0.10(E_{<t})`, `upper = forecast + q_0.90(E_{<t})` computed strictly from earlier out-of-sample residuals `first[j] - forecast[j]` (`min_residual_samples=16`), yielding `173` scored rows (`1980-09-30`..`2025-06-30`) with MAE `2.1012` vs baseline MAE `2.5638` and coverage `0.8439`.
- **Exclusions (`72` quarters):** `6` incomplete vintage triplets (`1995:Q4`, `2003:Q3`, `2018:Q4`, `2025:Q3`, `2025:Q4`, `2026:Q3`), `10` quarters missing required calendar lags (`1965:Q3`–`1966:Q2`, `1996:Q1`–`1996:Q4`, `2026:Q1`–`2026:Q2`), `40` training warmup quarters, and `16` residual calibration warmup quarters.

### 4. Offline API & verification (`engine/api.py`, `tests/`)
- `engine/api.py` loads only checked-in `data/` artifacts (`provenance.json`, `eda_summary.json`, `evaluation_gdp_h1.json`) and validates all inputs (`400`/`422` for invalid `group`, `horizon`, dates, inverted ranges, out-of-range `level`, or empty filtered slices).
- Automated `pytest` suite (`22` tests in `tests/test_etl_and_data.py`, `tests/test_model_and_cutoff.py`, `tests/test_api_offline.py`) verifies SHA-256 provenance, mock-HTTP retries, missingness without zero coercion, non-collapsing calendar lags, future & later-revision perturbation invariance, independent metric recomputation, clean-checkout execution without `data/cache/`, and API 4xx rejection behavior.
