"""The accuracy series endpoint: the rows a dashboard plots.

A chart is a claim about the record, so these tests pin the things that would
make it a false one: rows that do not match the summary's scope rule, a
missing baseline, identity leaking into a public payload, and an ordering
that would draw time backwards.
"""
from datetime import date

from app.core.config import settings
from app.db.models import PredictionRecord, User
from app.db.repository import MarketDataRepository, PredictionRepository, UserRepository


def _seed_two_scored_forecasts(session_factory):
    """One demo-account forecast and one real-account forecast, both scored."""
    session = session_factory()
    users = UserRepository(session)
    demo = users.create(User(email=settings.demo_user_email, password_hash="x"))
    real = users.create(User(email="person@example.com", password_hash="x"))
    MarketDataRepository(session).upsert_many(
        [
            {
                "date": date(2026, 1, 2),
                "symbol": "DEMO",
                "open": 100,
                "high": 102,
                "low": 99,
                "close": 100,
                "volume": 1000000,
                "source_provider": "test",
            },
            {
                "date": date(2026, 1, 5),
                "symbol": "DEMO",
                "open": 100,
                "high": 104,
                "low": 99,
                "close": 103,
                "volume": 1200000,
                "source_provider": "test",
            },
        ]
    )
    predictions = PredictionRepository(session)
    for user_id, predicted in ((demo.id, 104), (real.id, 101)):
        predictions.add(
            user_id=user_id,
            symbol="DEMO",
            prediction_date=date(2026, 1, 2),
            predicted_close=predicted,
            expected_change_pct=0,
            model="test-model",
            cached=False,
        )
    assert predictions.evaluate_pending("DEMO") == 2
    session.close()


def test_series_plots_the_same_sample_the_summary_counts(client, session_factory):
    _seed_two_scored_forecasts(session_factory)

    summary = client.get("/api/v1/public/accuracy").json()
    payload = client.get("/api/v1/public/accuracy/series").json()

    assert payload["status"] == "ok"
    assert payload["scope"] == "real"
    assert payload["window"]["scored"] == summary["overall"]["evaluated_predictions"] == 1
    assert payload["window"]["symbols"] == ["DEMO"]
    assert payload["window"]["first_date"] == payload["window"]["last_date"] == "2026-01-05"

    row = payload["series"][0]
    assert row["symbol"] == "DEMO"
    assert row["prediction_date"] == "2026-01-02"
    assert row["actual_date"] == "2026-01-05"
    assert row["predicted_close"] == 101
    assert row["actual_close"] == 103
    # The baseline is the close on the forecast's own basis session.
    assert row["baseline_close"] == 100
    assert row["absolute_error"] == 2
    assert row["direction_correct"] is True
    for forbidden in ("user_id", "email", "user", "account"):
        assert forbidden not in row
    assert "demo account is excluded" in payload["methodology"]


def test_series_scopes_and_empty_state(client, session_factory):
    empty = client.get("/api/v1/public/accuracy/series").json()
    assert empty["status"] == "insufficient_data"
    assert empty["series"] == []
    assert empty["window"] == {
        "scored": 0,
        "first_date": None,
        "last_date": None,
        "symbols": [],
        "duplicates_collapsed": 0,
    }

    _seed_two_scored_forecasts(session_factory)

    demo = client.get("/api/v1/public/accuracy/series?scope=demo").json()
    assert demo["window"]["scored"] == 1
    assert demo["series"][0]["predicted_close"] == 104
    assert demo["series"][0]["absolute_error"] == 1
    assert "demo backtest" in demo["methodology"]

    everything = client.get("/api/v1/public/accuracy/series?scope=all").json()
    assert everything["window"]["scored"] == 2
    assert "not the published track record" in everything["methodology"]

    assert client.get("/api/v1/public/accuracy/series?scope=everything").status_code == 422


def test_series_is_ordered_oldest_first(client, session_factory):
    """A chart reads left to right in time, so the rows must arrive in that order."""
    session = session_factory()
    market = MarketDataRepository(session)
    market.upsert_many(
        [
            {
                "date": date(2026, 1, day),
                "symbol": "DEMO",
                "open": 100,
                "high": 102,
                "low": 99,
                "close": 100 + day,
                "volume": 1000000,
                "source_provider": "test",
            }
            for day in (2, 5, 6, 7)
        ]
    )
    predictions = PredictionRepository(session)
    for basis in (date(2026, 1, 2), date(2026, 1, 5)):
        predictions.add(
            user_id=None,
            symbol="DEMO",
            prediction_date=basis,
            predicted_close=101,
            expected_change_pct=0,
            model="test-model",
            cached=False,
        )
    predictions.evaluate_pending("DEMO")
    session.close()

    payload = client.get("/api/v1/public/accuracy/series").json()
    dates = [row["actual_date"] for row in payload["series"]]
    assert dates == sorted(dates)
    assert len(dates) == 2
def _seed_a_forecast_stored_twice(session_factory):
    """One forecast, written twice: a repeat request that missed the cache."""
    session = session_factory()
    users = UserRepository(session)
    demo = users.create(User(email=settings.demo_user_email, password_hash="x"))
    MarketDataRepository(session).upsert_many(
        [
            {
                "date": date(2026, 1, 2),
                "symbol": "DEMO",
                "open": 100,
                "high": 102,
                "low": 99,
                "close": 100,
                "volume": 1000000,
                "source_provider": "test",
            },
            {
                "date": date(2026, 1, 5),
                "symbol": "DEMO",
                "open": 100,
                "high": 104,
                "low": 99,
                "close": 103,
                "volume": 1200000,
                "source_provider": "test",
            },
        ]
    )
    predictions = PredictionRepository(session)
    predictions.add(
        user_id=demo.id,
        symbol="DEMO",
        prediction_date=date(2026, 1, 2),
        predicted_close=104,
        expected_change_pct=0,
        model="test-model",
        cached=False,
    )
    # The repeat row a cache miss would have written: same forecast, new row.
    session.add(
        PredictionRecord(
            user_id=demo.id,
            symbol="DEMO",
            prediction_date=date(2026, 1, 2),
            predicted_close=104.0,
            expected_change_pct=0.0,
            model="test-model",
            cached=False,
        )
    )
    session.commit()
    assert predictions.evaluate_pending("DEMO") == 2
    session.close()


def test_series_reports_a_forecast_stored_twice_once(client, session_factory):
    """The record's unit is one forecast, not one request: a repeat row must not
    make the sample look larger, and the collapse must be visible."""
    _seed_a_forecast_stored_twice(session_factory)

    payload = client.get("/api/v1/public/accuracy/series?scope=demo").json()
    summary = client.get("/api/v1/public/accuracy?scope=demo").json()

    assert payload["window"]["scored"] == 1
    assert payload["window"]["duplicates_collapsed"] == 1
    assert len(payload["series"]) == 1
    assert summary["overall"]["evaluated_predictions"] == 1


def test_series_reports_no_collapse_when_every_forecast_is_distinct(client, session_factory):
    _seed_two_scored_forecasts(session_factory)

    payload = client.get("/api/v1/public/accuracy/series").json()

    assert payload["window"]["duplicates_collapsed"] == 0
