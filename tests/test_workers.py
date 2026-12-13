from __future__ import annotations

import asyncio

import pytest
from arq import Retry

import app.workers.tasks as tasks
from app.core.config import settings
from app.market_data.base import MarketBar


class FakeProvider:
    name = "fake"

    def __init__(self, bars=None, error=None):
        self._bars = bars or []
        self._error = error

    def history(self, symbol, limit=100):
        if self._error is not None:
            raise self._error
        return [
            MarketBar(
                date=bar.date,
                symbol=symbol.upper(),
                open=bar.open,
                high=bar.high,
                low=bar.low,
                close=bar.close,
                volume=bar.volume,
            )
            for bar in self._bars
        ]


def make_bar(date, close=100.0):
    return MarketBar(
        date=date,
        symbol="DEMO",
        open=close - 1,
        high=close + 1,
        low=close - 2,
        close=close,
        volume=1000,
    )


@pytest.fixture()
def worker_env(monkeypatch, session_factory):
    monkeypatch.setattr(tasks, "get_session", session_factory)
    return session_factory


def test_refresh_market_data_ingests_bars(worker_env, monkeypatch):
    monkeypatch.setattr(
        tasks,
        "get_market_data_provider",
        lambda: FakeProvider([make_bar("2025-01-02"), make_bar("2025-01-03")]),
    )

    result = asyncio.run(tasks.refresh_market_data({"job_try": 1}, "demo"))

    assert result["symbol"] == "DEMO"
    assert result["fetched"] == 2
    assert result["inserted"] == 2
    assert result["predictions_evaluated"] == 0


def test_refresh_market_data_retries_on_failure(worker_env, monkeypatch):
    monkeypatch.setattr(
        tasks,
        "get_market_data_provider",
        lambda: FakeProvider(error=ValueError("provider down")),
    )

    with pytest.raises(Retry):
        asyncio.run(tasks.refresh_market_data({"job_try": 2}, "DEMO"))


def test_refresh_configured_markets_aggregates(worker_env, monkeypatch):
    monkeypatch.setattr(
        tasks,
        "get_market_data_provider",
        lambda: FakeProvider([make_bar("2025-01-02")]),
    )
    monkeypatch.setattr(settings, "market_data_symbols", "DEMO,OTHER")
    monkeypatch.setattr(settings, "nse_symbols", "")

    result = asyncio.run(tasks.refresh_configured_markets({"job_try": 1}))

    assert result == {
        "symbols": 2,
        "fetched": 2,
        "inserted": 2,
        "predictions_evaluated": 0,
    }


def test_worker_settings_registers_tasks():
    from app.workers.worker import WorkerSettings

    assert tasks.refresh_market_data in WorkerSettings.functions
    assert tasks.refresh_configured_markets in WorkerSettings.functions
    assert len(WorkerSettings.cron_jobs) == 1



def test_forecast_slate_cron_uses_the_utc_settings(monkeypatch):
    """arq evaluates cron in UTC, so the slate settings are UTC hours.

    The setting names say _utc so nobody reads them as IST and schedules the
    run for the wrong side of midnight. This test fails if the worker goes
    back to an unqualified hour/minute or stops honouring the flag.
    """
    import app.workers.worker as worker

    monkeypatch.setattr(settings, "forecast_slate_enabled", False)
    assert all(job.coroutine is not worker.generate_forecast_slate for job in worker._cron_jobs())

    monkeypatch.setattr(settings, "forecast_slate_enabled", True)
    jobs = [job for job in worker._cron_jobs() if job.coroutine is worker.generate_forecast_slate]
    assert len(jobs) == 1
    assert jobs[0].hour == settings.forecast_slate_hour_utc
    assert jobs[0].minute == settings.forecast_slate_minute_utc
