"""Bounded daily forecast slate.

The public track record is only worth reading if the forecasts behind it
were recorded before their outcome existed, for a known set of symbols, on
a schedule nobody had to trigger by hand. This module builds that slate in
the worker, off the request path: one forward forecast per symbol per
completed trading day, stored against no user.

Rules, in the order they are applied:

- Bounded. At most ``forecast_slate_max_symbols`` symbols are considered in
  one run, and each run stores at most one row per symbol.
- Supported only. A symbol must be a registered NSE equity; anything else
  (index, metal, currency, foreign listing) is skipped, not coerced.
- Final bars only. The basis bar is the latest close that is eligible for
  the server clock (Asia/Kolkata, 16:00 IST settle buffer), and a bar that
  is still running is never used.
- Fresh only. A symbol whose latest eligible bar lags the slate's trading
  day is skipped rather than forecast from stale data.
- Before the outcome. A forecast is refused when a completed bar already
  exists after the basis bar: that outcome is known, so the row would not
  be a forward forecast.
- Idempotent. One slate row per (symbol, basis date); a re-run, a retry or
  a duplicate cron fire stores nothing new.

Nothing here calls a provider, and nothing here touches a user's own
predictions: slate rows carry ``user_id = NULL``.
"""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta, timezone

from contextlib import contextmanager

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.models import MarketBarRecord, PredictionRecord
from app.db.repository import MarketDataRepository
from app.market_data.holidays import calendar_covers, next_trading_day
from app.market_data.symbols import (
    UnsupportedSymbolError,
    describe_symbol,
    has_unsupported_exchange_suffix,
)
from app.services.bar_eligibility import max_eligible_bar_date

logger = logging.getLogger(__name__)

SLATE_USER_ID: int | None = None  # the slate belongs to no user
HISTORY_LIMIT = 500
MIN_FEATURE_BARS = 11  # build_prediction_features refuses fewer than this
DUPLICATE_LOOKBACK_DAYS = 30

STORED = "stored"
SKIP_DUPLICATE = "duplicate"
SKIP_UNSUPPORTED = "unsupported_symbol"
SKIP_NO_HISTORY = "no_history"
SKIP_SHORT_HISTORY = "insufficient_history"
SKIP_STALE = "stale_input"
SKIP_NOT_SETTLED = "basis_not_settled"
SKIP_OUTCOME_KNOWN = "outcome_known"
SKIP_MODEL_ERROR = "model_error"
SKIP_RUN_IN_PROGRESS = "run_in_progress"
SKIP_CALENDAR_UNCOVERED = "calendar_uncovered"
SKIP_TARGET_CLOSED = "target_session_closed"

# Arbitrary but stable advisory-lock key ("SSLT"): one slate at a time.
SLATE_LOCK_KEY = 0x53534C54


@contextmanager
def _slate_run_lock(session: Session):
    """Serialize overlapping slate runs on Postgres; a no-op elsewhere.

    The duplicate check alone cannot stop two workers that start at the same
    instant: both look, both see nothing, both insert. A session-scoped
    advisory lock makes the second run wait its turn or stand down, so the
    duplicate check is always looking at a finished run's rows.
    """
    bind = session.get_bind()
    dialect = getattr(getattr(bind, "dialect", None), "name", "")
    if dialect != "postgresql":
        yield True
        return
    acquired = bool(session.scalar(select(func.pg_try_advisory_lock(SLATE_LOCK_KEY))))
    try:
        yield acquired
    finally:
        if acquired:
            session.scalar(select(func.pg_try_advisory_unlock(SLATE_LOCK_KEY)))



def slate_symbol_list(symbols: list[str] | None = None) -> list[str]:
    """The symbols this run may consider, capped and de-duplicated.

    ``forecast_slate_symbols`` wins when set; otherwise the configured
    market-data list is used. Either way the list is upper-cased, ordered
    as configured and cut to ``forecast_slate_max_symbols``.
    """
    if symbols is not None:
        source = [str(value).strip().upper() for value in symbols if str(value).strip()]
    else:
        configured = [
            value.strip().upper()
            for value in settings.forecast_slate_symbols.split(",")
            if value.strip()
        ]
        source = configured or settings.market_data_symbol_list

    cap = max(0, int(settings.forecast_slate_max_symbols))
    ordered: list[str] = []
    for symbol in source:
        if symbol not in ordered:
            ordered.append(symbol)
    return ordered[:cap]


def _nse_equity(symbol: str) -> bool:
    """True when the symbol is a registered NSE equity the models cover."""
    if has_unsupported_exchange_suffix(symbol):
        return False
    try:
        info = describe_symbol(symbol)
    except UnsupportedSymbolError:
        return False
    return info.exchange == "NSE" and info.asset_class == "equity" and not info.is_index


def _history(session: Session, symbol: str, clock: datetime) -> list[MarketBarRecord]:
    """Stored bars that are not currently open, newest last."""
    return MarketDataRepository(session).list_history_excluding_open_session(
        symbol, limit=HISTORY_LIMIT, now=clock
    )


def _session_end(day: date) -> datetime:
    """When the given session's outcome exists: the exchange close, 15:30 IST.

    Deliberately earlier than SESSION_SETTLE (16:00), which is only our data
    buffer. Using the buffer here would let a forecast be created in the gap
    after the close but before the bar arrives, which is too late.
    """
    from app.services.bar_eligibility import IST, SESSION_CLOSE

    return datetime.combine(day, SESSION_CLOSE, tzinfo=IST)


def _is_completed(row: MarketBarRecord, clock: datetime) -> bool:
    """Whether this stored bar is a completed close for the given clock.

    Same exchange-aware rule ingestion and the wallet use, with the clock
    injected so the slate can be reasoned about (and tested) at a fixed time.
    """
    from app.market_data.base import MarketBar, drop_incomplete_bars

    try:
        info = describe_symbol(row.symbol)
    except UnsupportedSymbolError:
        return False
    stamp = MarketBar(
        date=row.date.isoformat(),
        symbol=row.symbol,
        open=0.0,
        high=0.0,
        low=0.0,
        close=0.0,
        volume=0,
    )
    return bool(
        drop_incomplete_bars(
            [stamp], exchange=info.exchange, timezone_name=info.timezone, now=clock
        )
    )


def _completed_bar_after(
    session: Session, symbol: str, basis: date, clock: datetime
) -> MarketBarRecord | None:
    """The first bar after ``basis`` that is a completed close, if any."""
    rows = list(
        session.scalars(
            select(MarketBarRecord)
            .where(MarketBarRecord.symbol == symbol, MarketBarRecord.date > basis)
            .order_by(MarketBarRecord.date.asc())
        ).all()
    )
    for row in rows:
        if _is_completed(row, clock):
            return row
    return None


def _existing_slate_dates(session: Session, symbols: list[str], since: date) -> set[tuple[str, date]]:
    rows = session.execute(
        select(PredictionRecord.symbol, PredictionRecord.prediction_date).where(
            PredictionRecord.user_id.is_(None),
            PredictionRecord.prediction_date >= since,
            PredictionRecord.symbol.in_(symbols) if symbols else False,
        )
    ).all()
    return {(symbol, day) for symbol, day in rows}


def generate_daily_slate(
    session: Session,
    *,
    now: datetime | None = None,
    predictor: object | None = None,
    symbols: list[str] | None = None,
) -> dict[str, object]:
    """Build one day's forward forecast slate, one run at a time.

    Overlapping runs never both store: the second one either waits for the
    lock or returns without writing.
    """
    clock = now or datetime.now(timezone.utc)
    if clock.tzinfo is None:
        clock = clock.replace(tzinfo=timezone.utc)
    with _slate_run_lock(session) as acquired:
        if not acquired:
            logger.info("forecast slate: another run holds the lock, standing down")
            return {
                "slate_date": max_eligible_bar_date(clock).isoformat(),
                "considered": len(slate_symbol_list(symbols)),
                "stored": 0,
                "skipped": {SKIP_RUN_IN_PROGRESS: 1},
                "symbols": [],
            }
        return _run_slate(session, clock=clock, predictor=predictor, symbols=symbols)


def _run_slate(
    session: Session,
    *,
    clock: datetime,
    predictor: object | None,
    symbols: list[str] | None,
) -> dict[str, object]:
    """Build one day's forward forecast slate and store it.

    Returns a summary: the slate's trading day, how many symbols were
    considered and stored, a per-reason skip count and the per-symbol
    outcome. A model failure for one symbol is recorded and skipped; it
    never aborts the slate.
    """
    eligible = max_eligible_bar_date(clock)

    wanted = slate_symbol_list(symbols)
    min_bars = max(MIN_FEATURE_BARS, int(settings.forecast_slate_min_history))

    summary: dict[str, object] = {
        "slate_date": eligible.isoformat(),
        "considered": len(wanted),
        "stored": 0,
        "skipped": {},
        "symbols": [],
    }
    outcomes: list[dict[str, object]] = []
    skipped: dict[str, int] = {}

    def skip(symbol: str, reason: str, detail: str = "") -> None:
        skipped[reason] = skipped.get(reason, 0) + 1
        outcomes.append({"symbol": symbol, "status": reason, "detail": detail})

    # First pass: supported symbols and the latest eligible close each one has.
    candidates: list[tuple[str, list[MarketBarRecord]]] = []
    for symbol in wanted:
        if not _nse_equity(symbol):
            skip(symbol, SKIP_UNSUPPORTED)
            continue
        rows = _history(session, symbol, clock)
        if not rows:
            skip(symbol, SKIP_NO_HISTORY)
            continue
        candidates.append((symbol, rows))

    settled_bases = [rows[-1].date for _, rows in candidates if rows[-1].date <= eligible]
    reference_date = max(settled_bases, default=None)

    existing = (
        _existing_slate_dates(session, [symbol for symbol, _ in candidates], eligible - timedelta(days=DUPLICATE_LOOKBACK_DAYS))
        if candidates
        else set()
    )

    model = predictor
    if model is None and candidates:
        from app.services.predictor import Predictor

        model = Predictor()

    pending: list[PredictionRecord] = []
    for symbol, rows in candidates:
        basis = rows[-1].date
        if basis > eligible:
            # The vendor already returned a bar our own settle rule does not
            # treat as final yet (NSE prints its close at 15:30 IST, the slate
            # waits until 16:00). Forecasting from the previous close would be
            # forecasting an outcome that has already happened.
            skip(symbol, SKIP_NOT_SETTLED, f"basis {basis.isoformat()} after {eligible.isoformat()}")
            continue
        if reference_date is not None and basis < reference_date:
            skip(symbol, SKIP_STALE, f"basis {basis.isoformat()} behind {reference_date.isoformat()}")
            continue
        if len(rows) < min_bars:
            skip(symbol, SKIP_SHORT_HISTORY, f"{len(rows)} bars")
            continue
        if (symbol, basis) in existing:
            skip(symbol, SKIP_DUPLICATE, basis.isoformat())
            continue
        completed = _completed_bar_after(session, symbol, basis, clock)
        if completed is not None:
            skip(symbol, SKIP_OUTCOME_KNOWN, f"completed bar {completed.date.isoformat()}")
            continue

        target = next_trading_day(basis)
        if not calendar_covers(basis) or not calendar_covers(target):
            # The static holiday list only covers sourced years. Without it a
            # weekday guess would label a holiday as a session, so stop here.
            skip(symbol, SKIP_CALENDAR_UNCOVERED, f"target {target.isoformat()}")
            continue
        if clock >= _session_end(target):
            # The target session has already closed. A late vendor bar does not
            # make a past close a new forecast, so nothing is stored for it.
            skip(symbol, SKIP_TARGET_CLOSED, f"target {target.isoformat()}")
            continue

        history = [
            {
                "date": row.date.isoformat(),
                "open": row.open,
                "high": row.high,
                "low": row.low,
                "close": row.close,
                "volume": row.volume,
            }
            for row in rows
        ]
        try:
            result = model.predict(symbol=symbol, history=history)  # type: ignore[union-attr]
        except Exception as exc:  # noqa: BLE001 - one symbol must not abort the slate
            logger.warning("forecast slate: model failed for %s: %s", symbol, exc)
            skip(symbol, SKIP_MODEL_ERROR, type(exc).__name__)
            continue

        pending.append(
            PredictionRecord(
                user_id=SLATE_USER_ID,
                # Unique per (symbol, basis session): a model change must not let
                # the same session count twice in the public record. The model
                # version stays on the row as metadata.
                slate_key=f"{symbol}:{basis.isoformat()}",
                symbol=symbol,
                prediction_date=basis,
                target_date=target,
                predicted_close=float(result["predicted_close"]),
                expected_change_pct=float(result["expected_change_pct"]),
                model=str(result["model"]),
                cached=False,
            )
        )
        outcomes.append(
            {
                "symbol": symbol,
                "status": STORED,
                "prediction_date": basis.isoformat(),
                "predicted_close": float(result["predicted_close"]),
            }
        )

    stored = 0
    if pending:
        try:
            session.add_all(pending)
            session.commit()
            stored = len(pending)
        except IntegrityError:
            # Another run committed one of these keys between our check and our
            # commit. Fall back to per-row inserts so the conflict costs one row,
            # not the whole slate.
            session.rollback()
            for record in pending:
                try:
                    session.add(record)
                    session.commit()
                    stored += 1
                except IntegrityError:
                    session.rollback()
                    skip(record.symbol, SKIP_DUPLICATE, "unique slate key")
        except SQLAlchemyError as exc:
            session.rollback()
            logger.exception("forecast slate: storing the slate failed")
            summary["error"] = type(exc).__name__

    summary["stored"] = stored
    summary["skipped"] = skipped
    summary["symbols"] = outcomes
    return summary
