from __future__ import annotations

import json
import os
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.api.public_rate_limit import enforce_public_rate_limit
from app.api.rate_limit_dependency import enforce_rate_limit
from app.api.schemas import (
    PredictionHistoryItem,
    PredictionRequest,
    PredictionResponse,
)
from app.auth.dependencies import get_current_user
from app.core.config import settings
from app.db.repository import lookup_symbol_supported
from app.db.models import MarketBarRecord
from app.db.database import get_session
from app.db.repository import MarketDataRepository, finality_metadata, PredictionRepository, WatchlistRepository
from app.market_data.factory import get_provider_for_symbol
from app.market_data.symbols import (
    describe_symbol,
    has_unsupported_exchange_suffix,
    lookup_symbol,
    normalize_symbol,
)
from app.market_data.yfinance_provider import YFinanceError
from app.services.indicators import compute_indicators
from app.services.screener import screen_universe
from app.market_data.ingestion import MarketDataIngestionService
from app.services.post_ingest import run_post_ingest
from app.market_data.redact import scrub_secrets
from app.market_data.twelve_data import TwelveDataError
from app.services.cache import PredictionCache
from app.services.record_breakdown import slate_breakdown
from app.services.predictor import ModelIncompatibleError, Predictor

def _supported_symbol(symbol: str | None) -> str:
    """Normalize an API symbol and refuse exchange-suffixed symbols the registry does not cover."""
    value = normalize_symbol(symbol)
    if has_unsupported_exchange_suffix(value):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "code": "UNSUPPORTED_SYMBOL",
                "message": f"{value} is not supported. Use a registered symbol without an exchange suffix.",
            },
        )
    return value


router = APIRouter()
predictor = Predictor()
cache = PredictionCache()


_SAMPLE_TAGS = {"csv-sample", "csv", "CSVMarketDataProvider"}
_PROVIDER_LABELS = {
    "csv-sample": "checked-in sample data (not live market data)",
    "csv": "checked-in sample data (not live market data)",
    "CSVMarketDataProvider": "local CSV file data (not live market data)",
    "yfinance_nse": "daily bars recorded as yfinance_nse (Yahoo Finance NSE path)",
    "twelve_data": "daily bars recorded as twelve_data (Twelve Data path)",
    "metals_fx": "metals/FX daily bars from Yahoo Finance (COMEX futures tickers for metals, spot tickers for FX; may be delayed)",
}


def _all_tags(snapshots: list[dict]) -> list[str]:
    return sorted(
        {t for row in snapshots for t in (row.get("source_providers") or [row["source_provider"]])}
    )


def _describe_sources(snapshots: list[dict]) -> str:
    """Label the data from the providers that actually produced the stored bars."""
    providers = _all_tags(snapshots)
    if not providers:
        return "no market data loaded"
    # A tag is only a label stored with the bar. Unrecognized tags are shown as
    # unverified, never promoted to a known provider.
    return "; ".join(
        _PROVIDER_LABELS.get(p) or f"unrecognized source tag '{p}' (unverified)"
        for p in providers
    )


# Render sets RENDER_GIT_COMMIT on every build; COMMIT_SHA and GIT_COMMIT cover
# other build paths and local containers. The first non-empty one is the marker.
_COMMIT_ENV_NAMES = ("COMMIT_SHA", "RENDER_GIT_COMMIT", "GIT_COMMIT")


def _commit_marker() -> str:
    """The revision this process was built from, or "unknown".

    A health check answers whether the process is up, not which code it is
    running. This field makes "is the new code actually serving" answerable
    without scraping a bundle hash out of the page HTML.
    """
    for name in _COMMIT_ENV_NAMES:
        value = os.environ.get(name, "").strip()
        if value:
            return value[:12]
    return "unknown"


@router.get("/health")
def health() -> dict[str, str]:
    return {
        "status": "ok",
        "service": "stocksense-ai",
        "commit": _commit_marker(),
    }


_overview_cache: dict[str, object] = {"payload": None, "expires": 0.0}
_OVERVIEW_CACHE_TTL_SECONDS = 600.0
_OVERVIEW_EMPTY_CACHE_TTL_SECONDS = 60.0
_OVERVIEW_INGEST_BUDGET = 8


def _latest_bars(repository: MarketDataRepository, symbol: str) -> list:
    return repository.list_history_excluding_open_session(symbol, limit=2)


@router.get(
    "/public/market-overview",
    dependencies=[Depends(enforce_public_rate_limit)],
)
def public_market_overview(
    request: Request,
    refresh: bool = Query(default=False),
) -> dict[str, object]:
    """Landing-page snapshot: latest stored close for each configured symbol.

    Unauthenticated and cached briefly in-process. It answers from stored rows and
    spends no provider budget: a page load waited up to 75 seconds while this route
    called providers for eight symbols, so the first screen sat on "Loading" long
    enough to read as broken. The daily refresh job keeps the bars current now, and
    the as-of line reports how current they are. `?refresh=true` still spends the
    old per-request budget for anyone who wants that behaviour deliberately.
    """
    now = time.time()
    cached = _overview_cache.get("payload")
    if cached is not None and now < float(_overview_cache.get("expires", 0.0)):
        return cached  # type: ignore[return-value]

    # During a cold start the bootstrap is already ingesting bars; this request
    # answers from what is stored and spends no provider budget of its own.
    starting = bool(getattr(request.state, "bootstrap_pending", False))

    session = get_session()
    snapshots: list[dict[str, object]] = []
    # Only a symbol with nothing stored is fetched here, so a first run on an empty
    # database still fills the page. Staleness is the daily refresh job's problem:
    # spending provider calls per page load is what made this route take up to 75s.
    ingest_budget = 0 if starting else _OVERVIEW_INGEST_BUDGET
    try:
        repository = MarketDataRepository(session)
        provider = None
        for symbol in settings.all_symbol_list:
            if has_unsupported_exchange_suffix(symbol):
                continue  # a misconfigured symbol must not stop the other snapshots
            stored = _latest_bars(repository, symbol)
            last_ingested = stored[-1].ingested_at if stored else None
            if last_ingested is not None and last_ingested.tzinfo is None:
                # SQLite returns naive datetimes even for timezone-aware columns.
                last_ingested = last_ingested.replace(tzinfo=timezone.utc)
            stale = (
                not stored
                or last_ingested
                < datetime.now(timezone.utc)
                - timedelta(minutes=settings.market_data_refresh_interval_minutes)
            )
            if (not stored or (refresh and stale)) and ingest_budget > 0:
                try:
                    provider = get_provider_for_symbol(symbol)
                    bars = provider.history(symbol, limit=2)
                    if bars:
                        repository.upsert_many(
                            [
                                {
                                    "date": date.fromisoformat(bar.date),
                                    "symbol": bar.symbol,
                                    "open": bar.open,
                                    "high": bar.high,
                                    "low": bar.low,
                                    "close": bar.close,
                                    "volume": bar.volume,
                                    "source_provider": getattr(
                                        provider,
                                        "name",
                                        provider.__class__.__name__,
                                    ),
                                }
                                for bar in bars
                            ]
                        )
                        stored = _latest_bars(repository, symbol)
                    ingest_budget -= 1
                except (TwelveDataError, YFinanceError, ValueError):
                    # A broken provider should not fail every remaining symbol.
                    ingest_budget = 0

            if not stored:
                continue
            latest = stored[-1]
            change_pct = None
            if len(stored) >= 2 and stored[-2].close:
                previous = float(stored[-2].close)
                change_pct = round(
                    ((float(latest.close) - previous) / previous) * 100,
                    2,
                )
            info = describe_symbol(latest.symbol)
            snapshots.append(
                {
                    "symbol": latest.symbol,
                    "name": info.name,
                    "exchange": info.exchange,
                    "currency": info.currency,
                    "timezone": info.timezone,
                    "date": latest.date.isoformat(),
                    "close": float(latest.close),
                    "change_pct": change_pct,
                    "source_provider": latest.source_provider,
                }
            )
        # One grouped query for every tag stored per symbol (not one per symbol), so older
        # bars from another source are not hidden by the latest bar.
        if snapshots:
            tags: dict[str, set[str]] = {}
            for sym, tag in session.execute(
                select(MarketBarRecord.symbol, MarketBarRecord.source_provider)
                .where(MarketBarRecord.symbol.in_([row["symbol"] for row in snapshots]))
                .distinct()
            ).all():
                tags.setdefault(sym, set()).add(tag)
            for row in snapshots:
                row["source_providers"] = sorted(tags.get(row["symbol"], {row["source_provider"]}))
    finally:
        session.close()

    payload = {
        "symbols": snapshots,
        "data_source": _describe_sources(snapshots),
        "source_providers": _all_tags(snapshots),
        "is_sample_data": bool(snapshots) and set(_all_tags(snapshots)) <= _SAMPLE_TAGS,
        "has_sample_data": bool(set(_all_tags(snapshots)) & _SAMPLE_TAGS),
        "has_unrecognized_source": any(t not in _PROVIDER_LABELS for t in _all_tags(snapshots)),
        "refreshed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "disclaimer": (
"Research and engineering project. Not investment advice. Not a "
            "SEBI-registered research analyst or investment adviser. Past "
            "model performance does not indicate future results. Do not "
            "trade on this. Market data may be delayed."),
    }
    missing = len(settings.all_symbol_list) - len(snapshots)
    ttl = (
        _OVERVIEW_CACHE_TTL_SECONDS
        if snapshots and missing == 0
        else _OVERVIEW_EMPTY_CACHE_TTL_SECONDS
    )
    if not starting:
        _overview_cache["payload"] = payload
        _overview_cache["expires"] = now + ttl
    return payload


_accuracy_cache: dict[str, object] = {"payload": None, "key": None, "expires": 0.0}


def invalidate_accuracy_cache() -> None:
    """Drop the cached public record. A scoring pass must never leave a stale claim on the page."""
    _accuracy_cache["payload"] = None
    _accuracy_cache["key"] = None
    _accuracy_cache["expires"] = 0.0
# Short enough that a scoring pass cannot leave a stale record on the page for long, and the
# ingest path invalidates it outright whenever it scores anything.
_ACCURACY_CACHE_TTL_SECONDS = 30.0


@router.get(
    "/public/accuracy",
    dependencies=[Depends(enforce_public_rate_limit)],
)
def public_accuracy(
    symbol: str | None = Query(default=None, max_length=32),
    scope: str = Query(default="real", max_length=8),
) -> dict[str, object]:
    """Live track record: stored predictions scored against realized closes.

    Unauthenticated, cached briefly, and compared against a last-close
    persistence baseline so the model has to beat "tomorrow = today" to show
    value. Sample sizes are part of the payload on purpose.

    ``scope=real`` (the default) publishes only forecasts made by real signed-in
    accounts. The shared demo account's forecasts are its own paper record and
    are served separately under ``scope=demo``, where the payload is labelled a
    demo backtest rather than the product's accuracy.
    """
    if scope not in ("real", "demo", "all"):
        raise HTTPException(
            status_code=422,
            detail="scope must be one of: real, demo, all",
        )
    key = normalize_symbol(symbol) or None
    now = time.time()
    cache_key = f"{key or '*'}:{scope}"
    cached = _accuracy_cache.get("payload")
    if (
        cached is not None
        and _accuracy_cache.get("key") == cache_key
        and now < float(_accuracy_cache.get("expires", 0.0))
    ):
        return cached  # type: ignore[return-value]

    session = get_session()
    try:
        repo = PredictionRepository(session)
        demo_email = settings.demo_user_email
        summaries = repo.public_accuracy(
            symbol=key, scope=scope, demo_email=demo_email
        )
        benchmark = repo.index_benchmark_for(
            repo.scored_records(symbol=key, scope=scope, demo_email=demo_email),
            settings.benchmark_index_symbol,
        )
        attribution = repo.accuracy_attribution(demo_email)
        # One average over the whole record hides the two things that decide what it
        # means: a newest slate that is one session scored against one day, and an
        # advantage that lives in a few symbols. Both come from the same rows the
        # summary is computed from, so the split cannot drift from the published
        # figures. This is one extra indexed read, on a cached endpoint.
        breakdown = slate_breakdown(
            repo.scored_series(symbol=key, scope=scope, demo_email=demo_email)
        )
    finally:
        session.close()

    total = sum(int(row["evaluated_predictions"]) for row in summaries)
    overall: dict[str, object] = {"evaluated_predictions": total}
    for field in (
        "mae",
        "mape_pct",
        "directional_accuracy_pct",
        "baseline_mae",
        "baseline_mape_pct",
        "baseline_directional_accuracy_pct",
        "improvement_vs_persistence_pct",
    ):
        weighted = [
            (float(row[field]), int(row["evaluated_predictions"]))
            for row in summaries
            if row[field] is not None
        ]
        denominator = sum(weight for _, weight in weighted)
        overall[field] = (
            round(sum(value * weight for value, weight in weighted) / denominator, 4)
            if denominator
            else None
        )
    if summaries:
        overall["first_prediction_date"] = min(
            str(row["first_prediction_date"]) for row in summaries
        )
        overall["last_prediction_date"] = max(
            str(row["last_prediction_date"]) for row in summaries
        )

    payload = {
        "status": "ok" if total else "insufficient_data",
        "scope": scope,
        "attribution": attribution,
        "overall": overall,
        "symbols": summaries,
        "benchmark_index": benchmark,
        "breakdown": breakdown,
        "methodology": (
            "Every forecast served by the API is stored when it is made and "
            "reconciled against the next available NSE close (Asia/Kolkata, "
            "trading days only). Only reconciled forecasts are counted. "
            + (
                "This view counts only forecasts made by real signed-in "
                "accounts; forecasts from the shared demo account are "
                "excluded and reported under attribution. "
                if scope == "real"
                else "This view is the shared demo account's own paper "
                "forecasts: a demo backtest, not the product's accuracy. "
                if scope == "demo"
                else "This view pools every scored forecast, including the "
                "demo account's; it is not the published track record. "
            )
            + "Baselines: last-close persistence (forecasting no change) and "
            "the NIFTY 50 index realized return over the same windows. This "
            "is a live evaluation record, not a backtest."
        ),
        "disclaimer": (
            "Research and engineering project. Not investment advice. Not a "
            "SEBI-registered research analyst or investment adviser. Past "
            "model performance does not indicate future results. Do not "
            "trade on this."
        ),
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    _accuracy_cache["payload"] = payload
    _accuracy_cache["key"] = cache_key
    _accuracy_cache["expires"] = now + _ACCURACY_CACHE_TTL_SECONDS
    return payload


_latest_predictions_cache: dict[str, object] = {"payload": None, "expires": 0.0}
_LATEST_PREDICTIONS_CACHE_TTL_SECONDS = 300.0


@router.get(
    "/public/predictions/latest",
    dependencies=[Depends(enforce_public_rate_limit)],
)
def public_latest_predictions() -> dict[str, object]:
    """Most recent stored prediction per symbol, anonymized.

    These are predictions the API actually served and persisted; each one is
    later reconciled against the realized close for the accuracy endpoint.
    """
    now = time.time()
    cached = _latest_predictions_cache.get("payload")
    if cached is not None and now < float(
        _latest_predictions_cache.get("expires", 0.0)
    ):
        return cached  # type: ignore[return-value]

    session = get_session()
    try:
        latest = PredictionRepository(session).latest_per_symbol()
    finally:
        session.close()

    # The newest basis session across the stored slate. A row on that date is a
    # forecast for the next session; a row older than it is a leftover the daily
    # slate no longer covers, and a reader has to be able to tell the two apart
    # without knowing what a slate is.
    latest = [record for record in latest if not _is_us_listing(record.symbol)]
    slate_date = max((record.prediction_date for record in latest), default=None)

    payload = {
        "slate_date": slate_date.isoformat() if slate_date else None,
        "predictions": [
            {
                "symbol": record.symbol,
                "prediction_date": record.prediction_date.isoformat(),
                "in_current_slate": (
                    slate_date is not None
                    and record.prediction_date == slate_date
                ),
                "basis_age_days": (
                    (slate_date - record.prediction_date).days
                    if slate_date is not None
                    else None
                ),
                "predicted_close": float(record.predicted_close),
                "expected_change_pct": float(record.expected_change_pct),
                "model": record.model,
            }
            for record in latest
        ],
        "disclaimer": (
"Research and engineering project. Not investment advice. Not a "
            "SEBI-registered research analyst or investment adviser. Past "
            "model performance does not indicate future results. Do not "
            "trade on this. Market data may be delayed."),
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    _latest_predictions_cache["payload"] = payload
    _latest_predictions_cache["expires"] = (
        now + _LATEST_PREDICTIONS_CACHE_TTL_SECONDS
    )
    return payload


@router.get(
    "/backtest/{symbol}",
    dependencies=[Depends(enforce_rate_limit)],
)
def backtest_symbol(
    symbol: str,
    limit: int = Query(default=500, ge=120, le=2000),
    current_user=Depends(get_current_user),
) -> dict[str, object]:
    """Walk-forward long/flat strategy vs buy-and-hold on stored daily bars.

    Fully disclosed: walk-forward out-of-sample predictions decide a
    long-or-flat position for the next bar; no transaction costs, no
    shorting, no leverage. Illustrative evaluation, not trading advice.
    """
    from app.services.backtest import run_backtest

    normalized = _supported_symbol(symbol)
    session = get_session()
    try:
        repository = MarketDataRepository(session)
        stored = repository.list_history_excluding_open_session(normalized, limit=limit)
        finality = finality_metadata(stored)
    finally:
        session.close()

    if len(stored) < 120:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "code": "INSUFFICIENT_HISTORY",
                "message": (
                    f"Not enough stored bars for '{normalized}' to backtest "
                    "(need at least 120)."
                ),
            },
        )

    import pandas as pd

    bars = pd.DataFrame(
        [
            {
                "date": row.date.isoformat(),
                "close": float(row.close),
                "volume": int(row.volume),
            }
            for row in stored
        ]
    )
    try:
        result = run_backtest(bars)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "BACKTEST_INPUT_ERROR", "message": str(exc)},
        ) from exc

    return {
        "symbol": normalized,
        "metrics": result.metrics,
        "equity_curve": result.equity_curve,
        "data_finality": finality,
        "assumptions": (
            "Walk-forward out-of-sample predictions; long when the model "
            "predicts an up move, flat otherwise. No transaction costs, no "
            "shorting, no leverage. Daily bars may be delayed."
        ),
        "disclaimer": (
            "Backtest over historical bars only. Research and engineering "
            "project. Not investment advice. Not a SEBI-registered research "
            "analyst or investment adviser. Past model performance does not "
            "indicate future results. Do not trade on this."
        ),
    }


def _is_us_listing(symbol: str) -> bool:
    """True for a US-exchange symbol.

    This product forecasts NSE equities. A handful of US mega-caps stay
    registered for comparison and older rows exist from before the universe was
    demoted, but they are not part of what the app serves, so they are kept out
    of the prediction lists rather than shown next to NSE names.
    """
    info = lookup_symbol(symbol)
    return info is not None and info.exchange == "US"


def _ingest_symbol(symbol: str, limit: int) -> dict[str, int | str]:
    symbol = _supported_symbol(symbol)
    session = get_session()
    try:
        repository = MarketDataRepository(session)
        prediction_repository = PredictionRepository(session)
        service = MarketDataIngestionService(
            get_provider_for_symbol(symbol),
            repository,
            prediction_repository,
        )
        result = service.ingest(symbol, limit=limit)
        # Same post-ingest hooks as the worker: failures propagate so the
        # caller can retry; dedupe makes retries safe.
        result.update(run_post_ingest(session, symbol))
        if result.get("predictions_evaluated"):
            invalidate_accuracy_cache()
        return result
    finally:
        session.close()


@router.post(
    "/stocks/{symbol}/ingest",
    dependencies=[Depends(enforce_rate_limit)],
)
def ingest_market_data(
    symbol: str,
    limit: int = Query(default=500, ge=20, le=5000),
) -> dict[str, int | str]:
    try:
        return _ingest_symbol(symbol, limit)
    except (ValueError, TwelveDataError, YFinanceError) as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail={
                "code": "MARKET_DATA_PROVIDER_ERROR",
                "message": scrub_secrets(str(exc)),
            },
        ) from exc


@router.get(
    "/stocks/{symbol}/history",
    dependencies=[Depends(enforce_rate_limit)],
)
def stock_history(
    request: Request,
    symbol: str,
    limit: int = Query(default=100, ge=1, le=5000),
) -> list[dict[str, object]]:
    normalized = _supported_symbol(symbol)
    if not normalized:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "code": "MARKET_DATA_INPUT_ERROR",
                "message": "Symbol is required.",
            },
        )

    session = get_session()
    try:
        repository = MarketDataRepository(session)
        stored = repository.list_history_excluding_open_session(normalized, limit=limit)
        last_ingested = stored[-1].ingested_at if stored else None
        if last_ingested is not None and last_ingested.tzinfo is None:
            # SQLite returns naive datetimes even for timezone-aware columns.
            last_ingested = last_ingested.replace(tzinfo=timezone.utc)
        stale = (
            not stored
            or last_ingested
            < datetime.now(timezone.utc)
            - timedelta(minutes=settings.market_data_refresh_interval_minutes)
        )

        # While the bootstrap is warming up, answer from stored rows and leave the
        # provider to the bootstrap instead of stacking another ingest on it.
        starting = bool(getattr(request.state, "bootstrap_pending", False))
        if (len(stored) < limit or stale) and not starting:
            try:
                provider = get_provider_for_symbol(normalized)
                bars = provider.history(normalized, limit=limit)
                if bars:
                    repository.upsert_many(
                        [
                            {
                                "date": date.fromisoformat(bar.date),
                                "symbol": bar.symbol,
                                "open": bar.open,
                                "high": bar.high,
                                "low": bar.low,
                                "close": bar.close,
                                "volume": bar.volume,
                                "source_provider": getattr(
                                    provider,
                                    "name",
                                    provider.__class__.__name__,
                                ),
                            }
                            for bar in bars
                        ]
                    )
                    PredictionRepository(session).evaluate_pending(normalized)
                    stored = repository.list_history_excluding_open_session(normalized, limit=limit)
            except (TwelveDataError, YFinanceError, ValueError) as exc:
                if not stored:
                    raise HTTPException(
                        status_code=status.HTTP_502_BAD_GATEWAY,
                        detail={
                            "code": "MARKET_DATA_PROVIDER_ERROR",
                            "message": scrub_secrets(str(exc)),
                        },
                    ) from exc

        if not stored:
            if starting:
                # Nothing stored for this symbol yet and the bootstrap owns the
                # provider calls: say it is still starting rather than "not found".
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail={
                        "code": "BOOTSTRAP_UNAVAILABLE",
                        "message": "Market data and models are still starting. Wait a moment and retry.",
                    },
                    headers={"Retry-After": "15"},
                )
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={
                    "code": "SYMBOL_NOT_FOUND",
                    "message": f"No market data found for symbol '{normalized}'.",
                },
            )

        return [
            {
                "date": row.date.isoformat(),
                "symbol": row.symbol,
                "open": row.open,
                "high": row.high,
                "low": row.low,
                "close": row.close,
                "volume": row.volume,
                "source_provider": row.source_provider,
            }
            for row in stored
        ]
    except SQLAlchemyError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "DATABASE_UNAVAILABLE",
                "message": "Market data is temporarily unavailable.",
            },
        ) from exc
    finally:
        session.close()


@router.get("/metrics", dependencies=[Depends(enforce_rate_limit)])
def metrics() -> dict[str, object]:
    metrics_path = Path("models/metrics.json")
    if not metrics_path.exists():
        return {
            "status": "not_available",
            "message": "Run the training module first.",
        }

    return json.loads(metrics_path.read_text(encoding="utf-8"))


@router.post(
    "/predict",
    response_model=PredictionResponse,
    dependencies=[Depends(enforce_rate_limit)],
)
def predict(
    request: PredictionRequest,
    current_user=Depends(get_current_user),
) -> PredictionResponse:
    symbol = _supported_symbol(request.symbol)
    history = [bar.model_dump() for bar in request.history]
    prediction_date = history[-1]["date"]

    # Stale-forecast guard: a "forecast" is only meaningful before its outcome
    # exists. If the database already holds a newer bar for this symbol, the
    # next close may already be known, so recording this as a live forecast
    # would pollute the scored track record. Refuse and ask for fresh data.
    # If the check itself cannot run (database down), the prediction proceeds:
    # reconciliation still only scores against strictly later bars.
    stale_session = get_session()
    try:
        latest_bar_date = stale_session.scalar(
            select(MarketBarRecord.date)
            .where(MarketBarRecord.symbol == symbol)
            .order_by(MarketBarRecord.date.desc())
            .limit(1)
        )
    except SQLAlchemyError:
        stale_session.rollback()
        latest_bar_date = None
    finally:
        stale_session.close()
    if latest_bar_date is not None and latest_bar_date > prediction_date:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "code": "STALE_FORECAST",
                "message": (
                    f"The history sent for {symbol} ends on {prediction_date.isoformat()}, "
                    f"but stored data already reaches {latest_bar_date.isoformat()}. "
                    "A forecast can only be recorded before its outcome exists. "
                    "Reload the latest price history and run the prediction again."
                ),
            },
        )

    cache_key = predictor.cache_key(symbol, history)

    cached = cache.get(cache_key)
    if cached is not None:
        cached["cached"] = True
        cached["persisted"] = False
        return PredictionResponse(**cached)

    try:
        result = predictor.predict(symbol=symbol, history=history)
    except ModelIncompatibleError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"code": "MODEL_INCOMPATIBLE", "message": "The saved prediction model does not match this version of the service. Predictions are unavailable until it is retrained."},
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "code": "PREDICTION_INPUT_ERROR",
                "message": str(exc),
            },
        ) from exc

    result["prediction_date"] = prediction_date
    result["data_as_of"] = prediction_date
    result["generated_at"] = datetime.now(timezone.utc).isoformat()
    cache.set(cache_key, result)

    persisted = False
    session = get_session()
    try:
        PredictionRepository(session).add(
            user_id=current_user.id,
            symbol=symbol,
            prediction_date=prediction_date,
            predicted_close=float(result["predicted_close"]),
            expected_change_pct=float(result["expected_change_pct"]),
            model=str(result["model"]),
            cached=False,
        )
        persisted = True
    except SQLAlchemyError:
        session.rollback()
    finally:
        session.close()

    result["persisted"] = persisted
    return PredictionResponse(**result)


@router.get(
    "/predictions",
    response_model=list[PredictionHistoryItem],
    dependencies=[Depends(enforce_rate_limit)],
)
def prediction_history(
    symbol: str | None = Query(default=None, max_length=32),
    limit: int = Query(default=20, ge=1, le=100),
    current_user=Depends(get_current_user),
) -> list[PredictionHistoryItem]:
    session = get_session()
    try:
        repository = PredictionRepository(session)
        records = repository.list_recent(
            user_id=current_user.id,
            symbol=(normalize_symbol(symbol) or None) if symbol else None,
            limit=limit,
        )
        records = [record for record in records if not _is_us_listing(record.symbol)]
        baseline = repository.baseline_closes_for(records)
        items = []
        for record in records:
            item = PredictionHistoryItem.model_validate(record)
            item.baseline_close = baseline.get((record.symbol, record.prediction_date))
            item.unevaluable = record.actual_date is None and lookup_symbol_supported(record.symbol) is False
            items.append(item)
        return items
    except SQLAlchemyError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "DATABASE_UNAVAILABLE",
                "message": "Prediction history is temporarily unavailable.",
            },
        ) from exc
    finally:
        session.close()


@router.get(
    "/predictions/evaluation",
    dependencies=[Depends(enforce_rate_limit)],
)
def prediction_evaluation(
    symbol: str | None = Query(default=None, max_length=32),
    current_user=Depends(get_current_user),
) -> dict[str, object]:
    session = get_session()
    try:
        repository = PredictionRepository(session)
        return repository.evaluation_summary(
            user_id=current_user.id,
            symbol=(normalize_symbol(symbol) or None) if symbol else None,
        )
    except SQLAlchemyError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "DATABASE_UNAVAILABLE",
                "message": "Prediction evaluation is temporarily unavailable.",
            },
        ) from exc
    finally:
        session.close()


@router.get(
    "/stocks/{symbol}/indicators",
    dependencies=[Depends(enforce_rate_limit)],
)
def stock_indicators(
    symbol: str,
    limit: int = Query(default=150, ge=60, le=1500),
) -> dict[str, object]:
    """Computed indicator series (SMA/EMA/RSI/MACD/Bollinger) over stored bars.

    Values are derived only from past and current bars (no lookahead). Leading
    entries are null until each indicator has enough history.
    """
    normalized = _supported_symbol(symbol)
    session = get_session()
    try:
        repository = MarketDataRepository(session)
        stored = repository.list_history_excluding_open_session(normalized, limit=limit)
        finality = finality_metadata(stored)
        if len(stored) < 60:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={
                    "code": "INSUFFICIENT_HISTORY",
                    "message": (
                        f"Not enough stored bars for '{normalized}' to compute "
                        "indicators (need at least 60)."
                    ),
                },
            )
        bars = [
            {
                "date": row.date.isoformat(),
                "open": row.open,
                "high": row.high,
                "low": row.low,
                "close": row.close,
                "volume": row.volume,
            }
            for row in stored
        ]
    finally:
        session.close()

    info = describe_symbol(normalized)
    payload = compute_indicators(bars)
    payload["symbol"] = normalized
    payload["data_finality"] = finality
    payload["exchange"] = info.exchange
    payload["currency"] = info.currency
    return payload


@router.get(
    "/symbols",
    dependencies=[Depends(enforce_rate_limit)],
)
def list_symbols() -> list[dict[str, str]]:
    """Configured symbol universe with exchange and currency metadata."""
    return [
        {
            "symbol": info.symbol,
            "name": info.name,
            "exchange": info.exchange,
            "currency": info.currency,
            "timezone": info.timezone,
            "asset_class": info.asset_class,
        }
        for info in (describe_symbol(s) for s in settings.all_symbol_list if not has_unsupported_exchange_suffix(s))
    ]


@router.get(
    "/watchlist",
    dependencies=[Depends(enforce_rate_limit)],
)
def get_watchlist(current_user=Depends(get_current_user)) -> dict[str, object]:
    session = get_session()
    try:
        symbols = WatchlistRepository(session).list_symbols(current_user.id)
    finally:
        session.close()
    return {"symbols": symbols}


@router.post(
    "/watchlist",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(enforce_rate_limit)],
)
def add_to_watchlist(
    payload: dict[str, str],
    current_user=Depends(get_current_user),
) -> dict[str, object]:
    symbol = _supported_symbol(str(payload.get("symbol", "")))
    if not symbol:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "WATCHLIST_INPUT_ERROR", "message": "Symbol is required."},
        )
    if symbol not in settings.all_symbol_list:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "code": "SYMBOL_NOT_SUPPORTED",
                "message": (
                    f"'{symbol}' is not in the configured universe. "
                    "Watchlists track symbols the platform has real data for."
                ),
            },
        )
    session = get_session()
    try:
        created = WatchlistRepository(session).add(current_user.id, symbol)
        symbols = WatchlistRepository(session).list_symbols(current_user.id)
    finally:
        session.close()
    return {"added": created, "symbols": symbols}


@router.delete(
    "/watchlist/{symbol}",
    dependencies=[Depends(enforce_rate_limit)],
)
def remove_from_watchlist(
    symbol: str,
    current_user=Depends(get_current_user),
) -> dict[str, object]:
    session = get_session()
    try:
        removed = WatchlistRepository(session).remove(current_user.id, normalize_symbol(symbol))
        symbols = WatchlistRepository(session).list_symbols(current_user.id)
    finally:
        session.close()
    if not removed:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "code": "WATCHLIST_ITEM_NOT_FOUND",
                "message": f"'{normalize_symbol(symbol)}' is not on the watchlist.",
            },
        )
    return {"removed": True, "symbols": symbols}


_screener_cache: dict[str, object] = {"payload": None, "key": None, "expires": 0.0}
_SCREENER_CACHE_TTL_SECONDS = 60.0


@router.get(
    "/screener",
    dependencies=[Depends(enforce_rate_limit)],
)
def screener(
    exchange: str | None = Query(default=None),
    min_change_pct: float | None = Query(default=None),
    max_change_pct: float | None = Query(default=None),
    min_rsi: float | None = Query(default=None, ge=0, le=100),
    max_rsi: float | None = Query(default=None, ge=0, le=100),
    above_sma20: bool | None = Query(default=None),
    min_volume: int | None = Query(default=None, ge=0),
    current_user=Depends(get_current_user),
) -> dict[str, object]:
    """Scan the configured universe on real computed metrics from stored bars."""
    cache_key = (exchange, min_change_pct, max_change_pct, min_rsi, max_rsi, above_sma20, min_volume)
    now = time.time()
    if (
        _screener_cache.get("payload") is not None
        and _screener_cache.get("key") == cache_key
        and now < float(_screener_cache.get("expires", 0.0))
    ):
        return _screener_cache["payload"]  # type: ignore[return-value]

    session = get_session()
    try:
        repository = MarketDataRepository(session)
        histories = {
            symbol: [
                {
                    "date": row.date.isoformat(),
                    "close": row.close,
                    "volume": row.volume,
                }
                for row in repository.list_history_excluding_open_session(symbol, limit=120)
            ]
            for symbol in settings.all_symbol_list
        }
    finally:
        session.close()

    results = screen_universe(
        histories,
        exchange=exchange,
        min_change_pct=min_change_pct,
        max_change_pct=max_change_pct,
        min_rsi=min_rsi,
        max_rsi=max_rsi,
        above_sma20=above_sma20,
        min_volume=min_volume,
    )
    payload = {
        "results": results,
        "scanned": sum(1 for bars in histories.values() if len(bars) >= 21),
        "universe": len(settings.all_symbol_list),
        "disclaimer": "Metrics are computed from stored daily bars, which may be delayed.",
    }
    _screener_cache["payload"] = payload
    _screener_cache["key"] = cache_key
    _screener_cache["expires"] = now + _SCREENER_CACHE_TTL_SECONDS
    return payload
