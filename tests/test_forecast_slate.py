"""The daily forecast slate: bounded, idempotent, session-aware, forward only.

Everything here runs against a local in-memory database and a stub model.
No provider, no network, no user's data.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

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

    # 15:45 is after the 15:30 close, so a forecast for Monday the 14th is too
    # late even though no bar for it exists yet.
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

    assert before_settle["stored"] == 0
    assert before_settle["skipped"][forecast_slate.SKIP_TARGET_CLOSED] == 1
    assert after_settle["stored"] == 1
    assert [row.prediction_date for row in _slate_rows(session)] == [date(2026, 12, 14)]
    assert [row.target_date for row in _slate_rows(session)] == [date(2026, 12, 15)]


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


def test_slate_key_is_unique_per_symbol_and_session(session_factory):
    """A model change cannot make the same session count twice."""
    session = session_factory()
    _seed(session, "INFY")

    first = generate_daily_slate(
        session, now=SATURDAY_MORNING, predictor=StubPredictor(), symbols=["INFY"]
    )
    assert first["stored"] == 1

    class NewModelPredictor(StubPredictor):
        def predict(self, *, symbol: str, history: list[dict]) -> dict[str, object]:
            out = super().predict(symbol=symbol, history=history)
            out["model"] = "stub-model-v2"
            return out

    # Same session, different model version: the key is the same, so nothing new
    # is stored even though the model label changed.
    second = generate_daily_slate(
        session, now=SATURDAY_MORNING, predictor=NewModelPredictor(), symbols=["INFY"]
    )
    assert second["stored"] == 0
    rows = _slate_rows(session)
    assert len(rows) == 1
    assert rows[0].slate_key == f"INFY:{LAST_BAR.isoformat()}"


def test_a_conflicting_key_costs_one_row_not_the_slate(session_factory):
    """A row that loses the unique-key race is skipped; the rest still commit."""
    session = session_factory()
    _seed(session, "INFY")
    _seed(session, "RELIANCE")
    # Simulate another run having committed INFY's key while we were predicting.
    session.add(
        PredictionRecord(
            user_id=None,
            slate_key=f"INFY:{LAST_BAR.isoformat()}",
            symbol="INFY",
            prediction_date=LAST_BAR,
            predicted_close=1.0,
            expected_change_pct=0.0,
            model="other-run",
            cached=False,
        )
    )
    session.commit()

    summary = generate_daily_slate(
        session,
        now=SATURDAY_MORNING,
        predictor=StubPredictor(),
        symbols=["INFY", "RELIANCE"],
    )

    assert summary["stored"] == 1
    assert summary["skipped"][SKIP_DUPLICATE] == 1
    keys = sorted(row.slate_key for row in _slate_rows(session))
    assert keys == [f"INFY:{LAST_BAR.isoformat()}", f"RELIANCE:{LAST_BAR.isoformat()}"]


def test_target_session_is_the_next_trading_day(session_factory):
    """A Friday basis forecasts Monday, and the row says so."""
    session = session_factory()
    _seed(session, "INFY")  # ends Friday 2026-12-11

    generate_daily_slate(
        session, now=SATURDAY_MORNING, predictor=StubPredictor(), symbols=["INFY"]
    )

    row = _slate_rows(session)[0]
    assert row.prediction_date == date(2026, 12, 11)
    assert row.target_date == date(2026, 12, 14)


def test_target_session_skips_a_listed_nse_holiday(session_factory):
    """Christmas Day is listed, so a Thursday basis targets Monday the 28th."""
    session = session_factory()
    _seed(session, "INFY", end=date(2026, 12, 24))

    generate_daily_slate(
        session,
        now=datetime(2026, 12, 24, 22, 45, tzinfo=IST),
        predictor=StubPredictor(),
        symbols=["INFY"],
    )

    row = _slate_rows(session)[0]
    assert row.prediction_date == date(2026, 12, 24)
    assert row.target_date == date(2026, 12, 28)


def test_a_sourced_calendar_year_is_forecast(session_factory):
    """2027 is sourced from the exchange's list, so its first session is a target, not a skip."""
    session = session_factory()
    _seed(session, "INFY", end=date(2026, 12, 31))

    summary = generate_daily_slate(
        session,
        now=datetime(2026, 12, 31, 22, 45, tzinfo=IST),
        predictor=StubPredictor(),
        symbols=["INFY"],
    )

    assert summary["stored"] == 1
    assert _slate_rows(session)[0].target_date == date(2027, 1, 1)


def test_an_uncovered_calendar_year_fails_closed(session_factory):
    """The sourced lists stop at 2027, so a 2028 target is refused, not guessed."""
    session = session_factory()
    _seed(session, "INFY", end=date(2027, 12, 31))

    summary = generate_daily_slate(
        session,
        now=datetime(2027, 12, 31, 22, 45, tzinfo=IST),
        predictor=StubPredictor(),
        symbols=["INFY"],
    )

    assert summary["stored"] == 0
    assert summary["skipped"][forecast_slate.SKIP_CALENDAR_UNCOVERED] == 1
    assert _slate_rows(session) == []


def test_a_closed_target_session_is_not_forecast(session_factory):
    """Delayed data cannot turn a past close into a new forecast."""
    session = session_factory()
    _seed(session, "INFY", end=date(2026, 12, 14))  # Tuesday's bar never arrived

    summary = generate_daily_slate(
        session,
        now=datetime(2026, 12, 15, 17, 0, tzinfo=IST),  # Tuesday, after its 16:00 close
        predictor=StubPredictor(),
        symbols=["INFY"],
    )

    assert summary["stored"] == 0
    assert summary["skipped"][forecast_slate.SKIP_TARGET_CLOSED] == 1
    assert _slate_rows(session) == []


def test_the_gap_between_close_and_bar_arrival_is_too_late(session_factory):
    """After the 15:30 close the outcome exists, even if no bar has arrived."""
    session = session_factory()
    _seed(session, "INFY", end=date(2026, 12, 14))

    summary = generate_daily_slate(
        session,
        now=datetime(2026, 12, 15, 15, 45, tzinfo=IST),  # Tuesday, after its 15:30 close
        predictor=StubPredictor(),
        symbols=["INFY"],
    )

    assert summary["stored"] == 0
    assert summary["skipped"][forecast_slate.SKIP_TARGET_CLOSED] == 1
    assert _slate_rows(session) == []


def test_before_the_close_the_target_is_still_forecastable(session_factory):
    """The same setup one hour earlier is a legitimate forward forecast."""
    session = session_factory()
    _seed(session, "INFY", end=date(2026, 12, 14))

    summary = generate_daily_slate(
        session,
        now=datetime(2026, 12, 15, 14, 0, tzinfo=IST),  # Tuesday, before its close
        predictor=StubPredictor(),
        symbols=["INFY"],
    )

    assert summary["stored"] == 1
    assert _slate_rows(session)[0].target_date == date(2026, 12, 15)
