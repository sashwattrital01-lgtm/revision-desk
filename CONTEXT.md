# Revision Desk · shared contract

Read this and ARCHITECTURE.md first, check Git status. Stay inside this independent project. The backend specialist owns `feat/foundation` and all Python files, dependencies, normalized datasets and analysis. Record completed modules, schema, results, commands and limitations below. The lead alone implements the UI and owns final QA and publication. No PRs or pushes by contributors.

## Question and model

Reconstruct first-release US real GDP growth versus later revisions, and what a prior-information growth model could have forecast. Use Philadelphia Fed Real-Time Data Set for Macroeconomists https://www.philadelphiafed.org/surveys-and-data/real-time-data-research/real-time-data-set-for-macroeconomists especially first, second and third releases of ROUTPUT. Use raw direct official downloads and genuine dated observations. Aim for long quarterly series with rolling/expanding regularized forecast against persistence, using lagged first releases and additional release variables if reliable. A conservative one-quarter-ahead lag-only forecast is acceptable when nowcast release dates unavailable, state cutoff. No later revision leakage. Include an empirical training-residual prediction band. Only derived observations with attribution in Git. Document terms and source notes.
Default group is 'gdp' (only one needed). Horizon [1] quarter. Level is growth warning threshold in annualized percent points (e.g. min -5 max 5 step 0.25 default 0). Dates are ISO quarter-end. Main actual=first-release GDP growth, forecast, baseline, lower, upper in annualized percentage points (2.5 means 2.5%). Each row includes second, third, revision=third minus first, and flipped boolean (did the first and third move across the selected below-threshold warning?); include origin_date/latest predictable input quarter when possible. Summary adds flips, mean_abs_revision and mean_revision. Use only comparable complete rows. Show macro vintage sensitivity honestly.

## Service contract

Python 3.11 with uv, pyproject.toml (package=false), uv.lock, FastAPI, pytest, Ruff. Module `engine.api:app` lives in engine/api.py. The app runs offline against checked-in public/derived artifacts. No UI or static hosting code. The lead integrates serving and Docker.
- GET /health returns status.
- GET /api/v1/meta returns JSON {groups:[{id:string,label:string}], horizons:[number], default_group:string, default_horizon:number, source:string, source_url:string, methodology:string, limitations:string}.
- GET /api/v1/replay accepts query group (ID), horizon (integer), start and end (inclusive ISO YYYY-MM-DD), level (number), all optional. Defaults use all held-out dates. Reject invalid and empty combinations with 4xx. Return {group,horizon,level,bounds:{start,end},control:{min,max,step,default},rows,summary}. Bounds describe full available dates for group/horizon, independent of filters. Control is level slider limits. Every row has date:ISO, actual, forecast, lower, upper, baseline (finite numbers) plus the domain fields above. Rows chronological, unique. Summary {n,mae,baseline_mae,coverage,...} for selected rows, coverage as fraction within inclusive lower and upper. No strings for numbers. Use consistent units. GET /api/v1/evidence returns JSON with source provenance and evaluation results.
- Validate against real responses and record any contract deviations. Never generate fake production observations.

## Handoffs

### Backend foundation (`feat/verified-vintages`)

- **Modules implemented:**
  - `engine/etl.py`: Cache-aware ingestion of Philadelphia Fed RTDSM `ROUTPUT` first/second/third releases (`https://www.philadelphiafed.org/-/media/FRBP/Assets/Surveys-And-Data/real-time-data/data-files/xlsx/routput_first_second_third.xlsx`, worksheet `DATA`, `YYYY:Qn` -> ISO quarter-end), exponential-backoff retries via `httpx`, SHA-256 verification, missing-marker preservation (`#N/A` -> `NaN`, never coerced to `0.0`). Produces `data/routput_releases.csv` and `data/provenance.json`.
  - `engine/eda.py`: Runnable EDA (`uv run --locked python -m engine.eda`) generating `data/eda_summary.json` (245 calendar quarters `1965-09-30`..`2026-09-30`, 239 complete triplets, pre-1991:Q4 GNP vs post-1991:Q4 GDP comparison, threshold crossings, largest revisions).
  - `engine/model.py`: Causal expanding-window AR(4)-Ridge (`alpha=10.0`, within-window feature standardization, unpenalized intercept) predicting `first[t]` from calendar lags `first[t-1..t-4]` versus actual persistence `first[t-1]`, plus empirical 80% prediction bands (`10th`/`90th` quantiles) from strictly earlier out-of-sample errors (`min_train_samples=40`, `min_residual_samples=16`). Generates `data/evaluation_gdp_h1.json`.
  - `engine/api.py`: Offline FastAPI app (`engine.api:app` / `create_app`) serving `/health`, `/api/v1/meta`, `/api/v1/replay`, and `/api/v1/evidence` from checked-in `data/` artifacts without requiring `data/cache/`.
- **API contract and verified behavior:**
  - `GET /health` -> `200`, `{"status": "ok", "dataset_quarters": 245, "complete_triplets": 239, "scored_rows": 173, "bounds": {"start": "1980-09-30", "end": "2025-06-30"}}`.
  - `GET /api/v1/meta` -> `200`, `groups=[{"id": "gdp", "label": "US Real GNP/GDP (ROUTPUT, Q/Q Annualized %)"}]`, `horizons=[1]`, `default_group="gdp"`, `default_horizon=1`, source URL, methodology, limitations.
  - `GET /api/v1/replay` -> `200`, optional `group`, `horizon`, `start`, `end`, `level` (slider `min=-5.0`, `max=5.0`, `step=0.25`, `default=0.0`); rejects unknown group/horizon, malformed dates, `start > end`, out-of-range/non-finite `level`, and empty date slices with `400`/`422`; keeps `bounds` independent of date filters; annotates each row with `origin_date`, `latest_input_quarter`, `actual`, `second`, `third`, `most_recent`, `revision` (`third - first`), `forecast`, `baseline`, `lower`, `upper`, `in_band`, `flipped`, and `scenario` (`false_alarm`, `missed_warning`, `confirmed_warning`, `clear`); computes `summary` (`n`, `mae`, `baseline_mae`, `rmse`, `baseline_rmse`, `coverage`, `flips`, `false_alarms`, `missed_warnings`, `confirmed_warnings`, `mean_revision`, `mean_abs_revision`) over selected rows.
  - `GET /api/v1/evidence` -> `200`, full provenance (URLs, SHA-256 digests, missingness), EDA summary, and evaluation results + excluded quarter log.
- **Measured real results (full held-out range `1980-09-30` to `2025-06-30`, `n=173`):**
  - Model MAE `2.1012` pp (RMSE `5.1419`) vs persistence baseline `first[t-1]` MAE `2.5638` pp (RMSE `6.396`).
  - Empirical 80% band coverage `0.8439` (`84.39%`).
  - Mean revision (`third - first`) `+0.1662` pp, mean absolute revision `0.5742` pp; at `level=0.0`, `5` flips (`2` false alarms, `3` missed warnings, `16` confirmed warnings).
  - Full-dataset EDA (`245` quarters, `239` complete triplets): `revision_1_3` mean `+0.1737` pp, MAE `0.5722` pp; `8` flips at `0.0%` between first and third (`17` between first and most recent).
- **Reproducibility commands:**
  - `uv run --locked python -m engine.etl` (uses `data/cache/routput_first_second_third.xlsx` when present, or pass `--refresh --allow-network`)
  - `uv run --locked python -m engine.eda`
  - `uv run --locked python -m engine.model`
  - `uv run --locked pytest -v` (`22 passed`)
  - `uv run --locked ruff check .` and `uv run --locked ruff format --check .`
- **Limitations & caveats:**
  - Pre-December 1991 observations (`1991:Q3` and earlier) in `ROUTPUT` measure Real GNP before BEA switched to Real GDP in December 1991; early historical vintages frequently report `Third == Second` (`31.43%` of pre-`1991:Q4` triplets vs `0.0%` afterward).
  - Documented BEA/Philadelphia Fed omissions and shutdown gaps (`1995:Q4` First; `2003:Q3` & `2018:Q4` Second; `2025:Q3`–`Q4` all three; `2026:Q3` Third) exclude `6` incomplete triplets and `10` quarters with missing required calendar lags (`1965:Q3`–`1966:Q2`, `1996:Q1`–`1996:Q4`, `2026:Q1`–`2026:Q2`), never coerced to zero.
  - Strictly lag-only forecast (no intra-quarter monthly indicators); `origin_date` is the quarter-end of `t-1`, whose advance estimate is published ~1 month into quarter `t` and ~3 months before `first[t]`.
  - Pandemic outliers (`2020:Q2` `-32.9038%`, `2020:Q3` `+33.0826%`) widen subsequent empirical quantile bands.

## Web application

The lead implemented the React and TypeScript client in `web/src`. The scenario controls query the service with the selected assumptions. The record explorer, case view, charts and exports share a single response. `serve.py` mounts compiled assets after the API routes. Run `npm --prefix web run build` and `npm --prefix web test` to exercise the production bundle.
