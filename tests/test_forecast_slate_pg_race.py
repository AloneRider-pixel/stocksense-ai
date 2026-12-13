"""Overlapping slate runs against a real PostgreSQL server.

Two workers firing the slate at the same moment must leave exactly one row for
the session: the advisory lock serialises them and the unique slate key is the
backstop. SQLite cannot prove either, so this runs only when
STOCKSENSE_TEST_PG_DSN is set (wired in CI)."""

from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

DSN = os.environ.get("STOCKSENSE_TEST_PG_DSN")

pytestmark = pytest.mark.skipif(
    not DSN, reason="STOCKSENSE_TEST_PG_DSN not set - needs a scratch Postgres"
)

IST = ZoneInfo("Asia/Kolkata")
LAST_BAR = date(2026, 12, 11)
SATURDAY_MORNING = datetime(2026, 12, 12, 10, 0, tzinfo=IST)


class StubPredictor:
    def predict(self, *, symbol: str, history: list[dict]) -> dict[str, object]:
        return {
            "predicted_close": float(history[-1]["close"]) * 1.01,
            "expected_change_pct": 1.0,
            "model": "stub-model",
            "cached": False,
        }


@pytest.fixture()
def pg_session_factory():
    from app.db.models import Base

    engine = create_engine(DSN)
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    yield factory
    engine.dispose()


def test_two_simultaneous_slates_store_one_row(pg_session_factory):
    from app.db.models import MarketBarRecord, PredictionRecord
    from app.services.forecast_slate import generate_daily_slate

    session = pg_session_factory()
    start = LAST_BAR - timedelta(days=39)
    for offset in range(40):
        session.add(
            MarketBarRecord(
                symbol="INFY",
                date=start + timedelta(days=offset),
                open=100.0,
                high=101.0,
                low=99.0,
                close=100.0,
                volume=1000,
                source_provider="test",
            )
        )
    session.commit()
    session.close()

    def run_once(_):
        own = pg_session_factory()
        try:
            return generate_daily_slate(
                own, now=SATURDAY_MORNING, predictor=StubPredictor(), symbols=["INFY"]
            )
        finally:
            own.close()

    with ThreadPoolExecutor(max_workers=4) as pool:
        summaries = list(pool.map(run_once, range(4)))

    check = pg_session_factory()
    try:
        rows = list(check.scalars(select(PredictionRecord)).all())
    finally:
        check.close()

    assert len(rows) == 1, [s["skipped"] for s in summaries]
    assert sum(int(s["stored"]) for s in summaries) == 1
