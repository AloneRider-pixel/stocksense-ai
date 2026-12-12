from arq import cron
from arq.connections import RedisSettings
from arq.worker import Worker

from app.core.config import settings
from app.workers.tasks import (
    generate_forecast_slate,
    refresh_configured_markets,
    refresh_market_data,
)


def _cron_jobs() -> list:
    """Scheduled work. The slate is opt-in, so a deployment that has not set
    FORECAST_SLATE_ENABLED runs exactly the jobs it ran before."""
    jobs = [
        cron(
            refresh_configured_markets,
            hour=settings.market_data_refresh_hour,
            minute=settings.market_data_refresh_minute,
            max_tries=3,
            timeout=900,
        )
    ]
    if settings.forecast_slate_enabled:
        jobs.append(
            cron(
                generate_forecast_slate,
                hour=settings.forecast_slate_hour_utc,
                minute=settings.forecast_slate_minute_utc,
                max_tries=3,
                timeout=900,
            )
        )
    return jobs


class WorkerSettings:
    functions = [refresh_market_data, refresh_configured_markets, generate_forecast_slate]
    cron_jobs = _cron_jobs()
    redis_settings = RedisSettings.from_dsn(settings.redis_url)
    max_jobs = 10
    job_timeout = 900
    max_tries = 3


if __name__ == "__main__":
    Worker(WorkerSettings).run()

