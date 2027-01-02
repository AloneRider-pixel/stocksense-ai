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

## A muhurat session is a real session on a holiday

`app/market_data/holidays.py` models full sessions only: a day is a trading day or it is not. The NSE calendar does not fit that cleanly, because the exchange holds a muhurat session - a short evening session - on a day it also declares a holiday. In 2027 that is 29 October, Diwali Laxmi Pujan, and the exchange's own note reads: "Muhurat Trading will be conducted on Friday, October 29, 2027 on account of Diwali Laxmi Pujan. Timings of Muhurat Trading shall be notified subsequently through a circular."

The resolution: 29 October 2027 stays in `NSE_HOLIDAYS_2027` as a holiday, the note above is carried verbatim in the file, and a forecast that would target that date is skipped rather than given a session time this module cannot represent. Skipping is the honest answer; inventing a 09:15-15:30 session for a one-hour evening session would produce a wrong target, and the code already refuses to guess rather than guess badly.

This is written down because it is the case a future editor is most likely to "fix" wrongly. Treating 29 October as a trading day looks like correcting an omission - the exchange does trade that day - but without a model for a short session, every horizon that crosses it is wrong by a day or mislabelled by hours. A muhurat session is a change to the session model, not a data change, and it should arrive as one.

## Fail closed, then find the source

A check that fails closed will eventually be under pressure to relax. The answer is always to find the source, never to loosen the check.

The 2027 calendar is the worked example. `CALENDAR_YEARS` covered 2026 only, and both callers refuse an unsourced year: `scripts/expected_session.py` exits with "no sourced NSE calendar for 2027", and `forecast_slate.py` skips every symbol as `SKIP_CALENDAR_UNCOVERED`. From 1 January the loop stored nothing, and two runs reported success while doing so - the freshness check ran before 16:00, so its lookback landed in 2026, and then every symbol was skipped. The record froze at 31 December for two days.

The fix was not a loosened calendar and not a weekday guess. It was NSE's own published 2027 holiday list, cited above `NSE_HOLIDAYS_2027`, with the weekend dates and the muhurat note carried as the exchange writes them. Within a day of that landing the loop stored forecasts again and the slate moved to 2027-01-01.

The general rule, because the same pressure will arrive at every fail-closed check in this product: a check that refuses to guess is doing its job, and a red run is the check telling the truth. Silence it by sourcing the data it needs, or leave it red and say why. The one thing not to do is teach it to guess, because a wrong session labelled confidently is worse than a stored nothing.

## The exchange's own file is the better source, and the aggregator is the copy

Checked on 2 January 2027 with one live fetch of the NSE Bhavcopy, no retries and no cookie handling: the file for 2026-12-31 held 2,997 equity rows and answered in 0.4 seconds; the file for 2027-01-01 held 2,993 rows in 0.1 seconds; and 2026-12-25, a holiday, came back as a clean skip whose reason says "no file for that session (holiday, or not published yet)". The closes are the exchange's own: RELIANCE 1231.0, TCS 2518.9, INFY 1086.4, SBIN 1083.0, ITC 296.3, LT 4200.0 for 31 December, which are the same numbers the app already held from the aggregator.

So the Bhavcopy is the authoritative source and the aggregator is a copy of it. The order of preference is therefore Bhavcopy first, aggregator as the fallback - not the reverse - once the Bhavcopy has survived a handful of sessions in the loop. Until then it runs behind the current provider so that a failure costs nothing.

Two rules for the fetcher, both from the way it is used rather than from caution: one GET per session, because the file is published once and the session is over, so there is nothing to poll; and no retry loop, because a 429 that is never provoked is a problem that never happens. A failed fetch logs its reason and waits for the next scheduled run.

A GitHub runner IP is not an ordinary client either. Any workflow that talks to this API must treat 429 as its own state with its own backoff rather than as "not ready yet", or it will fail intermittently and report the wrong reason.
