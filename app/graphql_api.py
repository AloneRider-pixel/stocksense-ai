"""A read-only GraphQL API over the rows this app actually stores.

The REST API answers one question per route. This exposes the same stored rows as a graph, so a
client can ask for an instrument, its recent bars and the forecasts scored against them in one
request instead of four.

Three fields, and every one of them reads the database this app already writes:

* ``instruments`` - the symbols that have stored bars, with their coverage and last close.
* ``bars``        - one symbol's stored daily bars.
* ``forecasts``   - stored forecasts with the error measured against the realized close.

WHAT THIS DELIBERATELY DOES NOT DO
----------------------------------
* No writes. Every field is a query; the schema has no mutation at all.
* No user data. ``forecasts`` filters ``user_id IS NULL``, which is the daily shared slate - the
  same rows ``/api/v1/public/predictions/latest`` serves. A prediction a signed-in user created is
  that user's row and is not exposed here, so this endpoint needs no authentication to be safe.
* No invented numbers. A forecast that has not been scored returns ``null`` for its error rather
  than 0, so "not measured yet" cannot be read as "no error".
* No silent truncation. A page size outside the range is an error naming the range, not a clamp:
  a caller that asked for 10,000 rows and received 200 has been told something false about its own
  query.
"""
from __future__ import annotations

import datetime as dt

import strawberry
from sqlalchemy import func, select
from strawberry.fastapi import GraphQLRouter

from app.db.database import get_session
from app.db.models import MarketBarRecord, PredictionRecord


# The largest page any field will serve. A single instrument-day bar is small, but the endpoint is
# public and unauthenticated, so the ceiling is part of the contract rather than a default.
MAX_LIMIT = 200


def _limit(value: int, field: str = "limit") -> int:
    """Return the page size, or refuse it. Never silently clamp."""
    if not isinstance(value, int) or isinstance(value, bool) or value < 1 or value > MAX_LIMIT:
        raise ValueError(f"{field} must be an integer between 1 and {MAX_LIMIT}")
    return value


def _symbol(value: str) -> str:
    """The stored symbol for a ticker a caller typed, or a refusal."""
    cleaned = (value or "").strip().upper()
    if not cleaned:
        raise ValueError("symbol must be a non-empty ticker, for example NIFTY50")
    return cleaned


@strawberry.type
class Bar:
    """One stored daily bar, exactly as the ingest wrote it."""

    date: dt.date
    open: float
    high: float
    low: float
    close: float
    volume: int


@strawberry.type
class Instrument:
    """A symbol with stored coverage, so a client can tell a real series from a single row.

    ``bars``/``forecasts`` are fields here as well as on the root query, which is the point of a
    graph: one request can ask for an instrument and the rows behind it, instead of one call for
    the symbol and two more for its data.
    """

    symbol: str
    # The coverage count, named apart from the ``bars`` field below: two fields cannot share a name,
    # and "how many bars exist" is not "the bars".
    bar_count: int
    first_date: dt.date
    last_date: dt.date
    last_close: float

    @strawberry.field(description="This symbol's most recent stored bars, oldest first.")
    def bars(self, limit: int = 30) -> list[Bar]:
        return _bars_for(self.symbol, _limit(limit))

    @strawberry.field(description="This symbol's stored forecasts, newest first. Shared slate only.")
    def forecasts(self, limit: int = 20) -> list[Forecast]:
        return _forecasts_for(self.symbol, _limit(limit))


@strawberry.type
class Forecast:
    """A stored forecast and the measurement that followed it.

    ``actual_close``, ``absolute_error`` and ``direction_correct`` are null until the realized
    close is stored. ``scored`` says which of the two states a row is in, so a client never has to
    infer "not measured" from a zero.
    """

    symbol: str
    prediction_date: dt.date
    target_date: dt.date | None
    predicted_close: float
    expected_change_pct: float
    model: str
    actual_close: float | None
    absolute_error: float | None
    direction_correct: bool | None

    @strawberry.field(description="True only when the realized close has been stored and the error computed.")
    def scored(self) -> bool:
        return self.actual_close is not None and self.absolute_error is not None


@strawberry.type
class Query:
    @strawberry.field(description="Symbols that have stored bars, most recently covered first.")
    def instruments(self, limit: int = 50) -> list[Instrument]:
        limit = _limit(limit)
        session = get_session()
        try:
            coverage = session.execute(
                select(
                    MarketBarRecord.symbol,
                    func.count(MarketBarRecord.id),
                    func.min(MarketBarRecord.date),
                    func.max(MarketBarRecord.date),
                ).group_by(MarketBarRecord.symbol)
            ).all()
            if not coverage:
                return []
            # The last close per symbol, in one statement: a window function keeps this to a single
            # round trip instead of one query per symbol.
            windowed = select(
                MarketBarRecord.symbol,
                MarketBarRecord.close,
                func.row_number()
                .over(
                    partition_by=MarketBarRecord.symbol,
                    order_by=(MarketBarRecord.date.desc(), MarketBarRecord.id.desc()),
                )
                .label("row_number"),
            ).subquery()
            last_close = {
                row.symbol: float(row.close)
                for row in session.execute(
                    select(windowed).where(windowed.c.row_number == 1)
                ).all()
            }
        finally:
            session.close()

        instruments = []
        for symbol, count, first, last in coverage:
            close = last_close.get(symbol)
            if close is None:
                # A symbol whose bars all vanished between the two statements is skipped rather
                # than reported with a placeholder price: an absent close is not a close.
                continue
            instruments.append(
                Instrument(
                    symbol=symbol,
                    bar_count=int(count),
                    first_date=first,
                    last_date=last,
                    last_close=close,
                )
            )
        instruments.sort(key=lambda item: (item.last_date, item.symbol), reverse=True)
        return instruments[:limit]

    @strawberry.field(description="A symbol's most recent stored bars, returned oldest first so a chart plots left to right.")
    def bars(self, symbol: str, limit: int = 30) -> list[Bar]:
        return _bars_for(_symbol(symbol), _limit(limit))

    @strawberry.field(
        description=(
            "Stored forecasts with their measured error, newest first. Shared slate only: rows a "
            "signed-in user created are not exposed."
        )
    )
    def forecasts(self, symbol: str | None = None, limit: int = 20) -> list[Forecast]:
        return _forecasts_for(_symbol(symbol) if symbol is not None else None, _limit(limit))


def _bars_for(symbol: str, limit: int) -> list[Bar]:
    """The most recent stored bars for one symbol, oldest first."""
    session = get_session()
    try:
        rows = (
            session.execute(
                select(MarketBarRecord)
                .where(MarketBarRecord.symbol == symbol)
                .order_by(MarketBarRecord.date.desc(), MarketBarRecord.id.desc())
                .limit(limit)
            )
            .scalars()
            .all()
        )
    finally:
        session.close()
    return [
        Bar(
            date=row.date,
            open=float(row.open),
            high=float(row.high),
            low=float(row.low),
            close=float(row.close),
            volume=int(row.volume),
        )
        for row in reversed(rows)
    ]


def _forecasts_for(symbol: str | None, limit: int) -> list[Forecast]:
    """Stored forecasts for one symbol (or all of them), newest first, shared slate only."""
    statement = select(PredictionRecord).where(PredictionRecord.user_id.is_(None))
    if symbol is not None:
        statement = statement.where(PredictionRecord.symbol == symbol)
    statement = statement.order_by(
        PredictionRecord.prediction_date.desc(), PredictionRecord.id.desc()
    ).limit(limit)
    session = get_session()
    try:
        rows = session.execute(statement).scalars().all()
    finally:
        session.close()
    return [
        Forecast(
            symbol=row.symbol,
            prediction_date=row.prediction_date,
            target_date=row.target_date,
            predicted_close=float(row.predicted_close),
            expected_change_pct=float(row.expected_change_pct),
            model=row.model,
            actual_close=None if row.actual_close is None else float(row.actual_close),
            absolute_error=None if row.absolute_error is None else float(row.absolute_error),
            direction_correct=row.direction_correct,
        )
        for row in rows
    ]


schema = strawberry.Schema(query=Query)
graphql_app = GraphQLRouter(schema)
