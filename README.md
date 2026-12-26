# Revision Desk

[![Verify](https://github.com/sashwattrital01-lgtm/revision-desk/actions/workflows/ci.yml/badge.svg)](https://github.com/sashwattrital01-lgtm/revision-desk/actions/workflows/ci.yml)

When does an economic warning survive the next two releases? Revision Desk lets an analyst compare the first, second and third US output estimates, move a warning threshold and inspect every quarter whose classification changed. A separate forecast test measures what the previous four first releases could predict.

![Revision Desk interactive dashboard](docs/overview.png)

[Mobile view](docs/mobile.png) · [Architecture and reproduction notes](ARCHITECTURE.md) · [Data and API contract](CONTEXT.md)

## What the backtest shows

**In Q1 2014, reported growth went from +0.1079% to −0.9849% to −2.9304%.** The first estimate would have cleared a 0% threshold. The third would have triggered a warning.

Across 173 scored quarters from Q3 1980 to Q2 2025, five first-to-third revisions crossed zero. Three added a warning and two lifted one. The mean absolute revision was 0.5742 percentage points. In the separate forecast evaluation, mean absolute error was 2.1012 points for ridge regression and 2.5638 for persistence. The nominal 80% band covered 84.39% of first estimates. The early part of the series measures real GNP.

## Try a decision

Open **Releases** at the default 0% warning level. Select **Q1 2014** from the changed quarters. Hover or focus a release marker to read the change to four decimal places. Choose **GDP era only** to start in Q4 1991. Move the threshold to 0.25%. The first estimate now also triggers a warning and that quarter leaves the list of reversals. Its forecast and reported growth rates stay fixed.

Use the date picker or its two sliders to narrow the evaluation window. Hover a chart or focus it and use the arrow keys. Press Enter on the history chart to select a record. **Export** downloads the current selection as CSV or a one-page PDF with assumptions and model results. **Method** compares errors on the same observations.

## Run locally

The checked-in snapshot supports offline analysis after installation. Use Python 3.11, uv, Node.js 24 and npm. On Windows, `./run.ps1` installs the locked dependencies, builds the client and starts the server. The equivalent commands work across platforms.

```sh
git clone https://github.com/sashwattrital01-lgtm/revision-desk.git
cd revision-desk
uv sync --locked --python 3.11
npm --prefix web ci
npm --prefix web run build
uv run --locked uvicorn serve:app --host 127.0.0.1 --port 8000
```

Open [the dashboard](http://127.0.0.1:8000) or [interactive API documentation](http://127.0.0.1:8000/docs). Request [an example scenario](http://127.0.0.1:8000/api/v1/replay?group=gdp&start=2014-03-31&end=2014-03-31&level=0) or inspect [evaluation metadata](http://127.0.0.1:8000/api/v1/evidence).

### Docker

```sh
docker build -t revision-desk .
docker run --rm -p 127.0.0.1:8000:8000 revision-desk
```

The image bundles the compiled client, service and snapshot for one origin. It runs as a non-root user. The health endpoint is `/health`.

## Data and methods

[The Federal Reserve Bank of Philadelphia](https://www.philadelphiafed.org/surveys-and-data/real-time-data-research/first-second-third) compiles Bureau of Economic Analysis releases in the [ROUTPUT workbook](https://www.philadelphiafed.org/-/media/FRBP/Assets/Surveys-And-Data/real-time-data/data-files/xlsx/routput_first_second_third.xlsx). The November 25, 2026 snapshot covers 245 quarters starting in Q3 1965. Growth is quarter over quarter at an annualized rate. The measure is real GNP through Q3 1991 and real GDP starting in Q4 1991. Some early third releases repeat the second.

The [derived panel](data/routput_releases.csv) preserves missing cells and genuine zeros. Six incomplete release triplets, ten quarters without all four calendar lags, 40 initial training observations and 16 calibration observations are excluded from scoring. The [source manifest](data/provenance.json) records file hashes. The model uses the preceding quarter’s first estimate **after its publication**, usually about a month into the target quarter. Quarter-end labels identify the measured periods. They do not represent publication dates or the precise information available at a policy meeting.

With $y_t$ the first estimate and $x_t$ the four prior first estimates standardized within the training sample, the expanding fit minimizes

$$
\sum_{j<t} (y_j - \beta_0 - x_j^\top \beta)^2 + 10 \|\beta\|_2^2.
$$

The persistence benchmark repeats $y_{t-1}$. The band adds the 10th and 90th percentiles of earlier out-of-sample errors to the forecast. Large pandemic errors affect later bands. Revisions are measured as the third release minus the first in percentage points. A warning changes if exactly one of those releases is strictly below the selected threshold. The third release can still be revised, and a single negative observation cannot establish a recession.

## Architecture

```mermaid
flowchart LR
    A["Philadelphia Fed"] --> B["Retry, cache and validate"]
    B --> C["Dated observations"]
    C --> D["EDA and quality checks"]
    C --> E["Forecast and baseline"]
    E --> F["Out-of-sample records"]
    F --> G["FastAPI scenarios"]
    G --> H["React and TypeScript"]
    H --> I["CSV and PDF"]
```

### Reproduce the analysis

Run from the repository root after installation. Rebuilding can fetch historical files and replace derived outputs. A changed upstream snapshot can produce different results. Use a separate checkout to preserve the published analysis.

```sh
# Optional network step to replace the published panel
# uv run --locked python -m engine.etl --refresh --allow-network
uv run --locked python -m engine.eda
uv run --locked python -m engine.model
```

### Verify the build

```sh
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked pytest -q
cd web
npm ci
npm run build
npx playwright install chromium
npm test
```

Playwright launches the real service on a temporary local port. To refresh the screenshots, run the final command with `CAPTURE=1` in the environment. For a hosted demo, deploy the container on port 8000 and check both the dashboard and the health endpoint before adding the public demo link here. This repository provides a local demo.
