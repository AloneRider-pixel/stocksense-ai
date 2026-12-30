# StockSense AI - Market Intelligence & Evaluation

[![CI](https://github.com/AloneRider-pixel/stocksense-ai/actions/workflows/ci.yml/badge.svg)](https://github.com/AloneRider-pixel/stocksense-ai/actions/workflows/ci.yml)
[![CodeQL](https://github.com/AloneRider-pixel/stocksense-ai/actions/workflows/codeql.yml/badge.svg)](https://github.com/AloneRider-pixel/stocksense-ai/actions/workflows/codeql.yml)
[![coverage](https://img.shields.io/endpoint?url=https%3A%2F%2Fraw.githubusercontent.com%2FAloneRider-pixel%2Fstocksense-ai%2Fbadges%2Fcoverage.json)](https://github.com/AloneRider-pixel/stocksense-ai/actions/workflows/ci.yml)
[![Docker image](https://github.com/AloneRider-pixel/stocksense-ai/actions/workflows/docker.yml/badge.svg)](https://github.com/AloneRider-pixel/stocksense-ai/actions/workflows/docker.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

**Status: the venture ended in November 2026; the product stayed live.** StockSense ran as a
venture from December 2025 to November 2026. The app and the demo are still up, and the daily
loop still scores every stored forecast against the realised close as it arrives. Free-tier
hosting sleeps when idle, so the first load can take a few minutes.

## Start here

1. **[Live demo](https://stocksense-ai-demo.onrender.com)** - one click signs you into the shared demo account. Free-tier hosting sleeps when idle, so the first load can take a few minutes.
2. **Track record** on the landing page - every stored forecast scored against the real close as it arrives, next to last-close persistence and the NIFTY 50 over the same windows.
3. **[docs/api.md](docs/api.md)** for the endpoint guide with real examples, and **[docs/graphql.md](docs/graphql.md)** for the read-only GraphQL endpoint.
4. **Run it yourself:** `docker compose up --build`, then `make test` - 446 test functions; CI runs the suite against PostgreSQL and enforces at least 85% coverage.

StockSense AI is an India-first model-evaluation sandbox: it displays market history for the NIFTY 50 universe (NSE equities), precious metals and INR currency pairs. Supported NSE-equity forecasts are stored and scored against observed closes. Gold, silver and FX predictions remain unsupported when source volume is zero; the app reports that limit rather than inventing volume.
The point is not the model; it is the evaluation discipline: measured error is always reported next to naive baselines (last-close persistence) and the NIFTY 50 index over the same windows, and nothing is deleted or restated.
Built with friends, with backend and model-evaluation work by [Himanshu Bisht](https://github.com/AloneRider-pixel) to demonstrate a production-shaped FastAPI + React system with honest, chronological model evaluation.

**Research and engineering project. Not investment advice. Not a SEBI-registered research analyst or investment adviser. Past model performance does not indicate future results. Do not trade on this.**

## Results at a glance

- **Sample benchmark** (`data/sample_prices.csv`, 180 rows, 5 walk-forward folds, 140 scored rows; measured 2026-12-20 on Python 3.10.12, pandas 2.3.3, scikit-learn 1.7.2): MAE **0.1654**, RMSE **0.2074**, directional accuracy **85.0%**, against a last-close baseline MAE of **0.2995**, which is 44.8% lower error than the baseline. Re-verify with `python scripts/verify_sample_evidence.py`; the metrics and prediction artifacts it checks are generated locally and gitignored, so a fresh clone has to generate them before the check can run. Method and caveats are under [Verified results](#verified-results).
- **Tests:** 446 test functions across 64 test files, counted on 2026-12-25; the earlier count of 430 across 59 files, on 2026-12-20, collected 517 cases with parametrisation. CI runs the suite against PostgreSQL on every push and enforces at least 85% coverage (see the CI and coverage badges).
- **Live track record:** every stored forecast is scored against the real close as it arrives, next to the same two baselines. A fresh deployment starts empty and fills in. That is the honest state, not a bug.

**Stack:** FastAPI · PostgreSQL · Redis · scikit-learn · React/Vite · Docker · GitHub Actions · Strawberry GraphQL

**API:** [endpoint guide with real examples](docs/api.md) · [read-only GraphQL endpoint](docs/graphql.md) (instruments, bars and scored forecasts in one request) · [live API docs (Swagger)](https://stocksense-ai-zvo7.onrender.com/docs) (free tier; the API took 3 to 4 minutes to wake from sleep when measured on 2026-11-27)

**Container:** the API ships as a Docker image built from the repo `Dockerfile` (migrations run before the server starts). A CI job builds the image and smoke-tests the running container against Postgres on every push; production runs the same image on Render.

## Try it in 2 minutes

1. Open the [live demo](https://stocksense-ai-demo.onrender.com). First load can take several minutes on free-tier hosting (3 to 4 minutes measured for the API on 2026-11-27).
2. Click **Live dashboard** - one click signs you into the shared demo account.
3. Pick an instrument pill to inspect history. Use a supported NSE equity for **Run prediction**. If it answers "still starting", the shared instance is finishing its first start after idling (about four minutes when measured on 2026-12-20); it runs once that finishes. Gold, silver and FX data can have zero volume, so predictions may be unavailable. Backtest is a historical simulation, not live performance.
4. Check the landing-page track record: every prediction is stored and scored against the real close, next to naive baselines.

## Live demo

Try the deployed app: [stocksense-ai-demo.onrender.com](https://stocksense-ai-demo.onrender.com)

Click **Live dashboard** on the landing page. One click signs you into a shared guest account; there is no email, password or signup, so this README publishes no shared credentials.

![StockSense AI dashboard](docs/screenshots/dashboard.png)

![StockSense AI prediction for RELIANCE, generated 20 December 2026](docs/screenshots/dashboard-prediction.png)

The demo serves real daily market data (Yahoo Finance for NSE equities, the NIFTY 50 index, metals, and FX; Twelve Data for optional US symbols; bars may be delayed). Metals come from COMEX futures tickers on Yahoo (delayed, not spot, not MCX). FX rates are indicative interbank levels, not executable prices. The live track record builds as stored forecasts are reconciled against real closes.

## Honest limits

- **Prediction scope:** zero-volume Gold, silver and FX inputs are unsupported. Historical model versions remain visible; pooled all-symbol statistics are not evidence of per-symbol accuracy.
- **Paper trading is a simulation:** fills use stored daily closes, not live quotes; there is no slippage, liquidity, or intraday execution model. It is practice software, not a trading system.
- **Alerts are not real-time:** they evaluate only when new daily bars are ingested and only on close-to-close crossings. They can fire late or not at all if ingestion stalls, and they are not investment advice.
- **Metals and FX sessions are weekdays only:** the vendor dates a bar on every UTC calendar day, including weekend stubs around the Friday close and the Sunday reopen. Those stubs are dropped at ingest, so gold's latest session is a weekday close. Weekend bars stored before that guard existed were removed (migration `0011_no_weekend_stub_bars`); no forecast, evaluation or account row was touched.

- **Free-tier hosting:** the demo sleeps when idle; first load can take several minutes while the instance wakes (3 to 4 minutes measured for the API on 2026-11-27).
- **Demo, not production:** the deployed instance handles demo traffic only; nothing here is load-tested for production use.
- **Backtest assumptions disclosed:** walk-forward out-of-sample, long/flat, no transaction costs, no shorting, no leverage. Past performance does not guarantee future results.
- **Track record starts empty:** a fresh deployment has no scored predictions yet; the accuracy cards fill in as real closes arrive. That is the honest state, not a bug.

## What it demonstrates

- JWT-authenticated accounts with user-scoped prediction history.
- Server-side Twelve Data integration and provider-secret isolation.
- Feature engineering with expanding-window walk-forward evaluation.
- Prediction generation and prediction-vs-actual reconciliation.
- Redis caching/rate limiting, PostgreSQL persistence, and background workers.
- Reproducible sample-data evaluation and evidence verification.
- India-first instrument registry: NIFTY 50 constituents, the NIFTY 50 index, spot gold/silver, and USD/INR, EUR/INR, GBP/INR pairs (INR, Asia/Kolkata, NSE holiday calendar).
- Public accuracy endpoint and landing-page track record comparing live tracked forecasts against last-close persistence and the NIFTY 50 index over the same windows.
- Forecast freshness guarantees: a prediction is rejected with `STALE_FORECAST` when stored data already covers a newer bar (a forecast can only be recorded before its outcome exists), and every prediction response carries `data_as_of` and `generated_at`, shown in the UI, so forecasts are always labelled with exactly what data they used.
- Account plan scaffolding: every account carries a `plan` label (all `free` today). There is no payment provider, checkout, or billing; nothing is for sale. The column only gives a future paid tier a place to live.
- Demo keep-alive: a scheduled GitHub Actions workflow (`.github/workflows/keepalive.yml`) pings the public frontend and backend health endpoints every 10 minutes. GitHub throttles scheduled workflows on low-activity repos (the previous every-14-minutes cron actually ran about every 11-16 hours), so each scheduled fire holds one job open for roughly six hours of pings instead of relying on the cron interval. It is best-effort, not an uptime guarantee.
- Walk-forward backtest view: long/flat model strategy vs buy-and-hold equity curve with max drawdown, assumptions disclosed.
- Paper-trading wallet (simulated only): virtual INR cash, market orders filled at stored daily closes, positions with weighted-average cost, realized/unrealized P&L, and rejection codes for stale or missing prices. No real money, no broker, no live quotes.
- Price alerts (simulated): crossing rules on stored daily closes with in-app notifications; no backfill of pre-existing history, no duplicate notifications on repeated or concurrent ingestion.

## Paper trading and alerts (simulated)

Two practice features run entirely on stored, possibly delayed daily bars. Neither routes real money, connects to a broker, or fetches live quotes.

**Paper wallet.** Every account starts with virtual ₹10,00,000. Market orders fill at the symbol's latest stored close; orders are rejected with explicit reason codes when there is no stored price (`NO_STORED_PRICE`), the stored price is stale relative to the NIFTY 50 universe (`STALE_PRICE`), or funds/holdings are insufficient. Positions track weighted-average cost; the wallet reports cash, market value, equity, and realized/unrealized P&L. Reset restores the virtual cash and clears the simulated history.

**Price alerts.** A rule fires when the latest stored close crosses the target in the chosen direction (above or below) relative to the previous stored close. Creating a rule pins its baseline to the latest stored bar, so history already past the target never fires as a "new" crossing. Each bar date can fire a rule at most once, even under repeated or concurrent ingestion; a fired rule stays active and re-arms for the next crossing on a newer bar. Alerts are evaluated in the background worker right after ingestion; evaluation failures are retried by the job queue rather than silently dropped.

**Delivery is in-app only.** Fired alerts appear under the notification bell. The notifier seam currently logs only - no email is sent to anyone. External delivery would be a separate, explicitly approved change.

## Architecture

```mermaid
graph TB
    UI[React Dashboard] --> API[FastAPI]
    API --> AUTH[Auth / authorization]
    API --> DATA[Market Data Provider]
    API --> MODEL[Prediction / feature pipeline]
    MODEL --> REDIS[(Redis)]
    MODEL --> PG[(PostgreSQL)]
    API --> EVAL[Evaluation APIs]
    WORKER[Background Worker] --> MODEL
```

## Stack

| Layer | Technology |
|---|---|
| API | FastAPI, Python |
| Data | PostgreSQL, SQLAlchemy, Alembic |
| Cache / limits | Redis, or in-process when `REDIS_URL` is unset |
| ML | scikit-learn / feature pipeline |
| Market data | Twelve Data |
| Frontend | React, Vite |
| Delivery | Docker, GitHub Actions |

## Evaluation contract

Evaluation is chronological: each prediction period is restricted to information available before that period. Sample-fixture results are reproducibility evidence, not universal or production performance claims.

A credible model-quality claim should include:
- a representative dataset and provenance;
- leakage controls and temporal boundaries;
- a baseline comparison;
- the metric definition and sample count;
- the environment/model version; and
- the producing commit or experiment artifact.

## Verified results

Local recheck on 2026-12-20 with Python 3.12.16: the test and coverage figures below come from one run of the command under [Verification](#verification) without PostgreSQL. The sample benchmark was measured separately at `50d13fc`. These are local results, not a claim about the deployed service.

**Test suite**
- 446 test functions across 64 test files (counted on 2026-12-25); the earlier count of 430 across 59 files on 2026-12-20 collected 517 cases with parametrisation. CI runs the suite against PostgreSQL, including the PostgreSQL-gated integration tests.
- That local run: 492 passed, 25 skipped (the PostgreSQL-gated tests), 0 failed, in 27.1 seconds, with `pytest -q --cov=app --ignore=tests/test_startup_timing_study.py`.
- Coverage from the same run: 90% of 4,321 statements (444 missed). CI provisions PostgreSQL, runs the gated tests and enforces at least 85%.

**Sample benchmark** (deterministic fixture - reproducibility evidence, not live forecast accuracy or financial performance)
- Dataset: `data/sample_prices.csv` (180 rows; 140 scored rows across 5 walk-forward folds). The verifier checks the dataset hash against the generated metrics; it does not enforce a fixed historical digest, so regenerating the dataset and metrics requires reviewing these published results again.
- Model: `ci-sample-v1`, produced by `python -m app.services.training --data-path data/sample_prices.csv --limit 1000 --model-version ci-sample-v1`.
- MAE 0.1654, RMSE 0.2074, directional accuracy 85.0%; last-close baseline MAE 0.2995 (44.8% improvement over the baseline). Measured 2026-12-20 at `50d13fc` on Python 3.10.12, pandas 2.3.3 and scikit-learn 1.7.2; the metrics and prediction files are gitignored, so regenerate them with the training command above before relying on these figures.
- `python scripts/verify_sample_evidence.py` re-verifies the stored evidence artifact.

## Quick start

**Prerequisites:** Python 3.11+ (3.12 was used for the verified results below), Node.js 22.12+ (CI uses 24) for the frontend, and Docker with the Compose plugin for the database and optional full-stack path.

Backend:

```bash
docker compose up -d postgres   # dev database matching the default dev DATABASE_URL
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
python -m app.db.migrate   # gated startup migration; bare `alembic upgrade head` also works for local dev
uvicorn app.main:app --reload
```

Frontend:

```bash
cd frontend
npm install
npm run dev
```

Full stack (local development only):

```bash
docker compose up --build
```

The sample values in `.env.example` and `docker-compose.yml` are development-only. The full-stack Compose ports bind to localhost, and production mode rejects placeholder JWT secrets, weak or local database URLs, unsecured Redis URLs, wildcard/local hosts, invalid database URLs, and non-HTTPS or wildcard CORS origins. See [the deployment guide](docs/deployment.md) before configuring production services.

## Verification

```bash
make lint
make test
make build-frontend
python scripts/verify_sample_evidence.py
```

For the deterministic sample pipeline:

```bash
python -m app.services.training --data-path data/sample_prices.csv --limit 1000 --model-version ci-sample-v1
```

## Security

Passwords are hashed, protected endpoints are user-scoped, provider secrets remain server-side, request validation is enforced, and Redis-backed rate limits protect API paths.

See [docs/security.md](docs/security.md), [docs/deployment.md](docs/deployment.md), and [SECURITY.md](SECURITY.md).

## Limitations

Forecasts are informational and are not investment advice. Backtest results can fail to generalize. Avoid presenting sample fixtures or historical simulations as guarantees of future market behavior.

- **NIFTY 50 universe is a snapshot:** index membership changes; the registry in `app/market_data/symbols.py` is the source of truth and can be refreshed.
- **Metals are spot, not MCX:** gold and silver are delayed USD spot indications from Yahoo Finance, not Indian exchange-traded contracts.
- **FX is indicative:** currency pairs are delayed interbank indications, not executable prices.
- **Data may be delayed:** providers used for the demo do not guarantee real-time or error-free data.

## Regulatory note

This is a personal research and engineering project. It is not investment advice, research-analyst output, or a recommendation to buy or sell any security, commodity, or currency. The operator is not a SEBI-registered research analyst or investment adviser. Past model performance does not indicate future results. Do not trade on this.

## Documentation

- [Architecture](docs/architecture.md)
- [Model evaluation](docs/model-evaluation.md)
- [Testing](docs/testing.md)
- [Benchmarks and measured results](docs/benchmarks.md)
- [Security](docs/security.md)
- [Operations](docs/operations.md)
- [Deployment](docs/deployment.md)
- [Engineering decisions](docs/engineering-decisions.md)

## Contribution standard

Preserve chronological evaluation boundaries, user-data isolation, provider-secret separation, deterministic evidence, and rate limiting. Behavioral changes should add or update regression tests.

## License

MIT
