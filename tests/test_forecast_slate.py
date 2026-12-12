"""The daily forecast slate: bounded, idempotent, session-aware, forward only.

Everything here runs against a local in-memory database and a stub model.
No provider, no network, no user's data.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from app.core.config import settings
from app.db.models import MarketBarRecord, PredictionRecord
from app.services import forecast_slate
from app.services.forecast_slate import (
    SKIP_DUPLICATE,
    SKIP_MODEL_ERROR,
    SKIP_SHORT_HISTORY,
    SKIP_STALE,
    SKIP_UNSUPPORTED,
    _completed_bar_after,
    generate_daily_slate,
)

IST = ZoneInfo("Asia/Kolkata")
LAST_BAR = date(2026, 12, 11)  # a Friday
SATURDAY_MORNING = datetime(2026, 12, 12, 10, 0, tzinfo=IST)


class StubPredictor:
    """Deterministic stand-in for the real model, recording what it was fed."""

    def __init__(self, fail_for: set[str] | None = None) -> None:
        self.fail_for = fail_for or set()
        self.calls: list[tuple[str, str]] = []

    def predict(self, *, symbol: str, history: list[dict]) -> dict[str, object]:
        self.calls.append((symbol, str(history[-1]["date"])))
        if symbol in self.fail_for:
            raise ValueError("stub model refused this symbol")
        last = float(history[-1]["close"])
        return {
            "predicted_close": round(last * 1.01, 4),
            "expected_change_pct": 1.0,
            "model": "stub-model",
            "cached": False,
        }


def _seed(session, symbol: str, days: int = 40, end: date = LAST_BAR, price: float = 100.0) -> None:
    start = end - timedelta(days=days - 1)
    for offset in range(days):
        day = start + timedelta(days=offset)
        session.add(
            MarketBarRecord(
                symbol=symbol,
                date=day,
                open=price,
                high=price + 1.0,
                low=price - 1.0,
                close=price,
                volume=1000,
                source_provider="test",
            )
        )
    session.commit()


def _slate_rows(session) -> list[PredictionRecord]:
    return list(session.query(PredictionRecord).order_by(PredictionRecord.symbol).all())


def test_slate_is_bounded(session_factory, monkeypatch):
    monkeypatch.setattr(settings, "forecast_slate_max_symbols", 2)
    session = session_factory()
    for symbol in ["INFY", "RELIANCE", "TCS", "SBIN", "ITC"]:
        _seed(session, symbol)

    summary = generate_daily_slate(
        session,
        now=SATURDAY_MORNING,
        predictor=StubPredictor(),
        symbols=["INFY", "RELIANCE", "TCS", "SBIN", "ITC"],
    )

    assert summary["slate_date"] == "2026-12-11"
    assert summary["considered"] == 2
    assert summary["stored"] == 2
    assert [row.symbol for row in _slate_rows(session)] == ["INFY", "RELIANCE"]


def test_slate_is_idempotent(session_factory):
    session = session_factory()
    _seed(session, "INFY")
    _seed(session, "RELIANCE")

    first = generate_daily_slate(
        session, now=SATURDAY_MORNING, predictor=StubPredictor(), symbols=["INFY", "RELIANCE"]
    )
    second = generate_daily_slate(
        session, now=SATURDAY_MORNING, predictor=StubPredictor(), symbols=["INFY", "RELIANCE"]
    )

    assert first["stored"] == 2
    assert second["stored"] == 0
    assert second["skipped"][SKIP_DUPLICATE] == 2
    assert len(_slate_rows(session)) == 2


def test_slate_uses_the_settled_close_for_the_clock(session_factory):
    """Before 16:00 IST the running day's close is not used; after it, it is."""
    session = session_factory()
    _seed(session, "INFY", end=LAST_BAR)
    _seed(session, "INFY", days=1, end=date(2026, 12, 14), price=101.0)  # Monday's vendor bar

    before_settle = generate_daily_slate(
        session,
        now=datetime(2026, 12, 14, 15, 45, tzinfo=IST),
        predictor=StubPredictor(),
        symbols=["INFY"],
    )
    after_settle = generate_daily_slate(
        session,
        now=datetime(2026, 12, 14, 16, 30, tzinfo=IST),
        predictor=StubPredictor(),
        symbols=["INFY"],
    )

    assert before_settle["stored"] == 1
    assert after_settle["stored"] == 1
    dates = sorted(row.prediction_date for row in _slate_rows(session))
    assert dates == [LAST_BAR, date(2026, 12, 14)]


def test_completed_bar_guard_is_clock_aware(session_factory):
    session = session_factory()
    _seed(session, "INFY", days=1, end=date(2026, 12, 14))

    assert (
        _completed_bar_after(session, "INFY", LAST_BAR, datetime(2026, 12, 14, 15, 45, tzinfo=IST))
        is None
    )
    completed = _completed_bar_after(
        session, "INFY", LAST_BAR, datetime(2026, 12, 14, 16, 30, tzinfo=IST)
    )
    assert completed is not None and completed.date == date(2026, 12, 14)


def test_slate_skips_stale_unsupported_and_short_history(session_factory, monkeypatch):
    monkeypatch.setattr(settings, "forecast_slate_min_history", 45)
    session = session_factory()
    _seed(session, "INFY", days=50)
    _seed(session, "RELIANCE", days=30, end=date(2026, 12, 4))  # lags the slate's trading day
    _seed(session, "TCS", days=40)  # right day, too little history for the configured window

    summary = generate_daily_slate(
        session,
        now=SATURDAY_MORNING,
        predictor=StubPredictor(),
        symbols=["INFY", "RELIANCE", "TCS", "AAPL", "GOLD", "NOSUCHXYZ"],
    )

    assert summary["stored"] == 1
    assert summary["skipped"] == {
        SKIP_STALE: 1,
        SKIP_SHORT_HISTORY: 1,
        SKIP_UNSUPPORTED: 3,
    }
    assert [row.symbol for row in _slate_rows(session)] == ["INFY"]


def test_model_failure_on_one_symbol_does_not_abort_the_slate(session_factory):
    session = session_factory()
    _seed(session, "INFY")
    _seed(session, "RELIANCE")

    summary = generate_daily_slate(
        session,
        now=SATURDAY_MORNING,
        predictor=StubPredictor(fail_for={"RELIANCE"}),
        symbols=["INFY", "RELIANCE"],
    )

    assert summary["stored"] == 1
    assert summary["skipped"][SKIP_MODEL_ERROR] == 1
    assert [row.symbol for row in _slate_rows(session)] == ["INFY"]


def test_slate_rows_belong_to_no_user_and_are_forward_dated(session_factory):
    session = session_factory()
    _seed(session, "INFY")
    predictor = StubPredictor()

    generate_daily_slate(session, now=SATURDAY_MORNING, predictor=predictor, symbols=["INFY"])

    row = _slate_rows(session)[0]
    assert row.user_id is None
    assert row.prediction_date == LAST_BAR
    assert row.model == "stub-model"
    assert row.actual_date is None
    # The model was fed the stored closes, never the open session.
    assert predictor.calls == [("INFY", LAST_BAR.isoformat())]
    assert forecast_slate.SLATE_USER_ID is None


def test_overlapping_runs_cannot_both_store(session_factory, monkeypatch):
    """A second run that cannot take the lock writes nothing at all."""
    session = session_factory()
    _seed(session, "INFY")

    from contextlib import contextmanager

    @contextmanager
    def _locked(_session):
        yield False  # another run holds the lock

    monkeypatch.setattr(forecast_slate, "_slate_run_lock", _locked)
    stood_down = generate_daily_slate(
        session, now=SATURDAY_MORNING, predictor=StubPredictor(), symbols=["INFY"]
    )

    assert stood_down["stored"] == 0
    assert stood_down["skipped"] == {forecast_slate.SKIP_RUN_IN_PROGRESS: 1}
    assert _slate_rows(session) == []

    monkeypatch.undo()
    after = generate_daily_slate(
        session, now=SATURDAY_MORNING, predictor=StubPredictor(), symbols=["INFY"]
    )
    assert after["stored"] == 1
