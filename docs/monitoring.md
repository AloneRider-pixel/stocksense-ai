# Monitoring

What watches the demo, and what it is allowed to conclude.

## The keep-warm job

`.github/workflows/keepalive.yml` holds the free API instance warm. Render sleeps a free
service after 15 minutes without traffic, and a sleeping instance needs about 70 seconds
to bootstrap, which is longer than a visitor will wait.

The job watches **readiness**, not liveness, because `/health/live` answers 200 while the
bootstrap is still pending. Each fire pings every 10 minutes and holds the job open for
nearly six hours, so four fires a day cover most of the clock.

## The defect it replaced (31 December 2026)

The probe treated any answer other than a 200, or a 503 carrying `bootstrap_elapsed_seconds`,
as a failure and exited. GitHub's shared runner IPs trip the API's own rate limiter, so the
probe was answered `429 Too Many Requests` - a response produced by the application itself,
and therefore proof that the instance was awake - and the job exited. Three runs in a row
died that way (30 Dec 16:05Z, 30 Dec 22:05Z, 31 Dec 06:21Z) and the instance slept, because
the thing watching it had given up.

The general shape, worth recognising elsewhere: **a readiness probe that treats 429 as a
failure reports a live service as dead, and a monitor that concludes "dead" is how a warm app
goes cold.** A rate limit is the service answering, not the service being absent. A check
should fail on the thing it is measuring, not on the shape of the answer.

The fix and its reasoning sit in the comment above the step in
`.github/workflows/keepalive.yml`. A 429 now logs and keeps the loop running. A 502, a failed
bootstrap, or a bootstrap past its budget still fails the run loudly, so the probe still tells
the truth when something is actually wrong.

## The landing page does not depend on it

The frontend never waits on the API for its first paint. `frontend/src/data/lastGood.json`
carries a saved copy of the public responses, the bundle inlines it, and the page labels it
with the time it was taken. `scripts/refresh_last_good.py` rewrites that file from the live
API and refuses to save unless both scopes (real, demo) come back as themselves.

That snapshot was refreshed by hand on 31 December 2026, while the Actions budget was in
question; the commit carries GitHub's default "Add files via upload" message rather than a
descriptive one, which is noted here so the history reads as what it was.
