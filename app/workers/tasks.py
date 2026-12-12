from __future__ import annotations

import asyncio
import logging

from arq import Retry

from app.core.config import settings
from app.db.database import get_session
from app.db.repository import MarketDataRepository, PredictionRepository
from app.market_data.factory import get_market_data_provider
from app.market_data.ingestion import MarketDataIngestionService
from app.market_data.symbols import has_unsupported_exchange_suffix
from app.services.forecast_slate import generate_daily_slate
from app.services.post_ingest import run_post_ingest

logger = logging.getLogger(__name__)


def _ingest_symbol(symbol: str) -> dict[str, int | str]:
    session = get_session()
    try:
        service = MarketDataIngestionService(
            provider=get_market_data_provider(),
            repository=MarketDataRepository(session),
            prediction_repository=PredictionRepository(session),
        )
        result = service.ingest(symbol, limit=settings.market_data_max_rows)
        try:
            result.update(run_post_ingest(session, symbol))
        except Exception:
            # Log and re-raise so arq retries the job: post-ingest failures
            # stay observable and retryable, never silently dropped. Per-bar
            # and per-date dedupe keep a retried ingest from duplicating
            # notifications or snapshots.
            logger.exception("post-ingest hooks failed for %s", symbol)
            raise
        return result
    finally:
        session.close()


async def refresh_market_data(ctx, symbol: str) -> dict[str, int | str]:
    try:
        return await asyncio.to_thread(_ingest_symbol, symbol)
    except Exception as exc:
        raise Retry(defer=ctx["job_try"] * 15) from exc


async def refresh_configured_markets(ctx) -> dict[str, int]:
    total_fetched = 0
    total_inserted = 0
    total_evaluated = 0

    for symbol in settings.market_data_symbol_list:
        if has_unsupported_exchange_suffix(symbol):
            # One unsupported ticker must not stop the symbols after it from refreshing.
            logger.warning("skipping unsupported symbol in refresh: %s", symbol)
            continue
        result = await refresh_market_data(ctx, symbol)
        total_fetched += int(result["fetched"])
        total_inserted += int(result["inserted"])
        total_evaluated += int(result["predictions_evaluated"])

    return {
        "symbols": len(settings.market_data_symbol_list),
        "fetched": total_fetched,
        "inserted": total_inserted,
        "predictions_evaluated": total_evaluated,
    }


def _build_forecast_slate() -> dict[str, object]:
    session = get_session()
    try:
        summary = generate_daily_slate(session)
        logger.info(
            "forecast slate for %s: stored %s of %s considered, skipped %s",
            summary["slate_date"],
            summary["stored"],
            summary["considered"],
            summary["skipped"],
        )
        return summary
    finally:
        session.close()


async def generate_forecast_slate(ctx) -> dict[str, object]:
    """Daily forward-forecast slate, run by the worker, never by a request."""
    try:
        return await asyncio.to_thread(_build_forecast_slate)
    except Exception as exc:
        raise Retry(defer=ctx["job_try"] * 60) from exc
