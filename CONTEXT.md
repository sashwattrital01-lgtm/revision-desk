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
