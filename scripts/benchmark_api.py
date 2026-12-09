"""Reproducible HTTP latency/throughput benchmark for the StockSense API.

Starts the real app under uvicorn on loopback (SQLite, no Redis, no market-data
calls), warms it up, then drives each endpoint with N concurrent clients and
prints p50/p95/p99 latency, requests/sec and the error count.

    python scripts/benchmark_api.py --requests 3000 --concurrency 16 --json out.json

Numbers describe THIS machine running client and server together on loopback.
They are a regression yardstick, not a production capacity claim.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import platform
import statistics
import subprocess
import sys
import tempfile
import time

import httpx

ENDPOINTS = ["/health/live", "/api/v1/health"]


def pct(sorted_ms: list[float], q: float) -> float:
    if not sorted_ms:
        return float("nan")
    idx = min(len(sorted_ms) - 1, max(0, int(round(q * (len(sorted_ms) - 1)))))
    return sorted_ms[idx]


async def hammer(base: str, path: str, total: int, concurrency: int) -> dict:
    latencies: list[float] = []
    errors = 0
    counter = iter(range(total))

    async def worker(client: httpx.AsyncClient) -> None:
        nonlocal errors
        for _ in counter:
            t0 = time.perf_counter()
            try:
                r = await client.get(path)
                ok = r.status_code == 200
            except httpx.HTTPError:
                ok = False
            latencies.append((time.perf_counter() - t0) * 1000)
            if not ok:
                errors += 1

    limits = httpx.Limits(max_connections=concurrency, max_keepalive_connections=concurrency)
    async with httpx.AsyncClient(base_url=base, limits=limits, timeout=10) as client:
        start = time.perf_counter()
        await asyncio.gather(*(worker(client) for _ in range(concurrency)))
        elapsed = time.perf_counter() - start
    ms = sorted(latencies)
    return {
        "endpoint": path,
        "requests": total,
        "concurrency": concurrency,
        "errors": errors,
        "rps": round(total / elapsed, 1),
        "p50_ms": round(pct(ms, 0.50), 2),
        "p95_ms": round(pct(ms, 0.95), 2),
        "p99_ms": round(pct(ms, 0.99), 2),
        "mean_ms": round(statistics.fmean(ms), 2),
    }


def wait_ready(base: str, timeout: float = 60) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if httpx.get(base + "/health/live", timeout=1).status_code == 200:
                return
        except httpx.HTTPError:
            time.sleep(0.3)
    raise SystemExit("server did not become ready")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--requests", type=int, default=3000)
    ap.add_argument("--concurrency", type=int, default=16)
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--json", help="write results to this path")
    args = ap.parse_args()

    tmp = tempfile.mkdtemp()
    env = dict(os.environ, DATABASE_URL=f"sqlite:///{tmp}/bench.db", LOG_LEVEL="WARNING",
               MARKET_DATA_PROVIDER="csv", ENVIRONMENT="development")
    server = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(args.port), "--log-level", "warning"],
        env=env,
    )
    base = f"http://127.0.0.1:{args.port}"
    try:
        wait_ready(base)
        asyncio.run(hammer(base, ENDPOINTS[0], 200, 4))  # warm-up
        results = [asyncio.run(hammer(base, p, args.requests, args.concurrency)) for p in ENDPOINTS]
    finally:
        server.terminate()
        server.wait(timeout=10)

    report = {
        "machine": {"python": platform.python_version(), "platform": platform.platform(), "cpus": os.cpu_count()},
        "results": results,
    }
    print(json.dumps(report, indent=2))
    if args.json:
        with open(args.json, "w") as fh:
            json.dump(report, fh, indent=2)


if __name__ == "__main__":
    main()
