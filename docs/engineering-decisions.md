# Engineering Decisions

## PostgreSQL as the system of record

Users, market bars, and prediction records are durable application state, so PostgreSQL is the source of truth. This keeps reconciliation and historical evaluation queryable and transactional.

## Redis for cache and job coordination

Redis is used for low-latency cache/rate-limit state and asynchronous job coordination. Cached data is treated as disposable so recovery does not depend on Redis durability.

## Provider adapter boundary

External market data is normalized behind a provider interface. This keeps ingestion, storage, and evaluation independent from a specific vendor and allows CSV-backed local testing.

## Walk-forward validation

Time-series validation uses expanding historical windows rather than random shuffling. This makes evaluation ordering explicit and avoids training on observations that occur after the test period.

## Prediction reconciliation

Predictions are persisted before their future outcomes are known. When a later market bar becomes available, the first subsequent trading observation is attached to the prediction so realized error can be measured without rewriting historical predictions.

## Operational startup

The containerized API applies database migrations before serving traffic, while liveness and readiness remain separate. This makes dependency state visible to orchestration and avoids treating a running process as proof that the application is ready.

## The portfolio risk view is free until a checkout exists

The risk view - drawdown, concentration and the NIFTY 50 comparison on a user's own holdings - is listed on the landing page under the paid tier, and it needs only a signed-in account: `POST /api/v1/portfolio/risk` and `POST /api/v1/portfolio/import` check authentication and a rate limit, not a plan. That is deliberate while the paid plan cannot be bought. A card that sells a feature nobody can purchase is worse than one whose feature is temporarily free, and taking the view away from accounts that already use it would be the only change here that costs a real person something.

The gate to add on the day a checkout exists: a plan check on those two routes, before the analysis runs, answering in the same error shape as the rest of the API. Until then the landing page says the paid plan is not on sale and that nothing on the site can take money, and that sentence has to stay true.

Related, and the reason this is written down: the risk view already existed as the app's Portfolio risk tab while the landing page still said "your own holdings in the risk view, once it ships". The work was the path to it and the correction of that sentence, not the panel. A daily improvement loop should check what already exists before building it a second time.

## The benchmark backfill is a top-up, not a ledger

The NIFTY 50 series that every excess-return number is measured against is refilled by `.github/workflows/benchmark-backfill.yml` from the same public history endpoint the app serves (`GET /api/v1/stocks/NIFTY50/history?limit=500`), after the NSE close on weekdays. It is a top-up: each run asks for the whole window and the endpoint answers with up to 500 sessions, so a run that does not happen leaves no hole. The next run re-reads the same window and gets whatever the provider has published since.

Checked on 2 January 2027, after the 1 January run failed at its sign-in step: the series held 500 sessions, 2024-12-20 to 2026-12-30, which is the endpoint's cap and also the provider's newest published session. The missed night changed nothing, and the next successful run has nothing to add until the provider publishes 31 December and later. A missed night becomes a real gap only when the stored series sits at the 500-session cap and the provider has published sessions newer than the newest stored row by more than a night; at that point the window slides and it is the oldest sessions that fall out, not the newest.

The failure was not a data problem and involved no stored credential. The step signs in through `POST /api/v1/auth/demo`, the same public demo sign-in a visitor uses, and six attempts over three minutes each came back fast with no token. The step discarded the status and the body, so the log could not say whether that was a 503 during a restart or the edge rate limiting the runner's IP - and the daily forecast loop has already hit 429 from a GitHub runner IP hard enough to carry a comment about it. The fix belongs in the step: wait for `/health/ready` before signing in, print the status and body on every failure, and back off far longer on 429 than on 503.

The rule worth carrying past this workflow: a GitHub runner IP is not an ordinary client. Any workflow that talks to this API must treat 429 as its own state with its own backoff, not as "not ready yet", or it will fail intermittently and report the wrong reason.
