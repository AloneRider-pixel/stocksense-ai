# Benchmarks and measured results

Everything here comes from a command in this repo. Re-run it to check it.
Environment for the numbers below: 1 vCPU Linux sandbox, Python 3.12.16, client and server on the same
machine over loopback, SQLite, no Redis, no external market-data calls. Treat them as a regression
yardstick, not a production capacity claim.

## API latency and throughput

Command: `python scripts/benchmark_api.py --requests 3000 --concurrency 16 --json bench.json`
(starts the real app under uvicorn, warms it up, then drives each endpoint).

| Endpoint | Concurrency | Requests | Errors | req/s | p50 | p95 | p99 |
|---|---|---|---|---|---|---|---|
| `/health/live` | 1 | 1,500 | 0 | 577.6 | 1.69 ms | 1.92 ms | 2.11 ms |
| `/api/v1/health` | 1 | 1,500 | 0 | 547.6 | 1.77 ms | 2.03 ms | 2.26 ms |
| `/health/live` | 16 | 3,000 | 0 | 400.2 | 21.84 ms | 123.58 ms | 202.02 ms |
| `/api/v1/health` | 16 | 3,000 | 0 | 384.1 | 23.30 ms | 128.48 ms | 195.54 ms |

At concurrency 16 on one shared core the load generator and the server compete for the CPU, so the
tail latency is mostly queueing. Run it on your own hardware for your own numbers.

## Test suite and coverage

Commands: `pytest -q --cov=app --ignore=tests/test_startup_timing_study.py`

- 2026-12-18 run on `14c6be9`, before the schema-gate and CLI test modules landed: 403 passed,
  23 skipped (PostgreSQL-gated), 0 failed, 88% of 3,707 statements.
- Current local run, 2026-12-20 on Python 3.12.16: 492 passed, 25 skipped (PostgreSQL-gated),
  0 failed in 27.1 seconds, 90% of 4,321 statements (444 missed). The same run is recorded in the
  README under [Verified results](../README.md#verified-results); these two places are meant to agree.
- CI provisions PostgreSQL, runs the gated tests and enforces at least 85% coverage; the coverage
  badge is published from that run.
- The suite has grown since the run above: 446 test functions across 64 test files (counted
  2026-12-25, the count of record in the README). A plain `grep -c 'def test_'` over the same tree
  on 2026-12-28 reads 454, and reads 444 on the 25 December tree, so the two methods differ by two
  and the README's count stays the record until someone recounts deliberately.
- `tests/test_startup_timing_study.py` is a slow timing study and is excluded from these runs.
- No 2026-12-28 measurement is recorded here: the pinned dependencies in `requirements.txt` (fastapi
  0.168.3 among them) are not installable in the environment this edit was prepared in, so the figures
  above are the 18 and 20 December runs and are dated as such. The pins were left alone rather than
  relaxed to make a number measurable.

Added tests cover the Twelve Data provider (retries, error payloads, parsing), the market-data CLI,
the training loader, and model training artifacts end to end (`app/market_data/twelve_data.py` 44% to 100%,
`app/services/training.py` 56% to 92%).
