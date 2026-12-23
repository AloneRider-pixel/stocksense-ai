"""The scored forecast record as data a chart can read.

`/public/accuracy` answers "how did the model do" with summary numbers.
A dashboard needs the rows behind those numbers, in time order, with the
last-close baseline for each forecast's own basis session, so a reader can
see whether the model beat "tomorrow = today" on that row rather than on an
average. This module serves exactly those rows, under the same attribution
scopes as the summary, and never includes identity.

It is deliberately not cached: the query is a small indexed read, and a
scored forecast that a visitor cannot see for thirty seconds is a worse
trade than the read it saves.
"""
from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query

from app.api.public_rate_limit import enforce_public_rate_limit
from app.core.config import settings
from app.db.database import get_session
from app.db.repository import PredictionRepository
from app.market_data.symbols import normalize_symbol

router = APIRouter(prefix="/public/accuracy", tags=["track record"])


@router.get("/series", dependencies=[Depends(enforce_public_rate_limit)])
def public_accuracy_series(
    scope: str = Query(default="real", max_length=8),
    symbol: str | None = Query(default=None, max_length=32),
) -> dict[str, object]:
    """One row per reconciled forecast, oldest first, with its baseline."""
    if scope not in ("real", "demo", "all"):
        raise HTTPException(
            status_code=422,
            detail="scope must be one of: real, demo, all",
        )
    key = normalize_symbol(symbol) or None
    session = get_session()
    try:
        repository = PredictionRepository(session)
        rows = repository.scored_series(
            scope=scope,
            demo_email=settings.demo_user_email,
            symbol=key,
        )
        collapsed = int(getattr(repository, "last_collapsed_duplicates", 0) or 0)
    finally:
        session.close()

    dates = sorted(str(row["actual_date"] or row["prediction_date"]) for row in rows)
    return {
        "status": "ok" if rows else "insufficient_data",
        "scope": scope,
        "window": {
            "scored": len(rows),
            "first_date": dates[0] if dates else None,
            "last_date": dates[-1] if dates else None,
            "symbols": sorted({str(row["symbol"]) for row in rows}),
            "duplicates_collapsed": collapsed,
        },
        "series": rows,
        "methodology": (
            "One row per forecast that has been reconciled against a realized "
            "NSE close. baseline_close is the close on the forecast's own "
            "basis session, so a reader can see whether the model beat "
            "'tomorrow = today' on that row rather than on an average. "
            + (
                "Only forecasts made by real signed-in accounts; the shared "
                "demo account is excluded."
                if scope == "real"
                else "The shared demo account's own paper forecasts: a demo "
                "backtest, not the product's accuracy."
                if scope == "demo"
                else "Every scored forecast, demo account included; not the "
                "published track record."
            )
        ),
        "disclaimer": (
            "Research and engineering project. Not investment advice. Not a "
            "SEBI-registered research analyst or investment adviser."
        ),
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
