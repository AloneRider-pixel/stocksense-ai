from datetime import date

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db.models import Base, PredictionRecord, User
from app.db.repository import (
    MarketDataRepository,
    PredictionRepository,
    UserRepository,
)


def test_prediction_repository_round_trip() -> None:
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)

    with Session(engine) as session:
        repository = PredictionRepository(session)
        created = repository.add(
            user_id=None,
            symbol="DEMO",
            prediction_date=date(2026, 1, 2),
            predicted_close=101.25,
            expected_change_pct=1.25,
            model="test-model",
            cached=False,
        )

        records = repository.list_recent(symbol="DEMO", limit=10)

    assert created.id == 1
    assert len(records) == 1
    assert records[0].symbol == "DEMO"
    assert records[0].prediction_date == date(2026, 1, 2)
    assert records[0].predicted_close == 101.25


def test_pending_prediction_is_evaluated_from_next_market_bar() -> None:
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)

    with Session(engine) as session:
        market = MarketDataRepository(session)
        market.upsert_many(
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
            user_id=7,
            symbol="DEMO",
            prediction_date=date(2026, 1, 2),
            predicted_close=104,
            expected_change_pct=4,
            model="test-model",
            cached=False,
        )

        assert predictions.evaluate_pending("DEMO") == 1
        evaluated = predictions.list_recent(user_id=7, limit=1)[0]

    assert evaluated.actual_date == date(2026, 1, 5)
    assert evaluated.actual_close == 103
    assert evaluated.absolute_error == 1
    assert evaluated.direction_correct is True


def test_public_accuracy_compares_against_persistence_baseline() -> None:
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)

    with Session(engine) as session:
        market = MarketDataRepository(session)
        market.upsert_many(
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
            user_id=None,
            symbol="DEMO",
            prediction_date=date(2026, 1, 2),
            predicted_close=104,
            expected_change_pct=4,
            model="test-model",
            cached=False,
        )
        assert predictions.evaluate_pending("DEMO") == 1

        summaries = predictions.public_accuracy()

    assert len(summaries) == 1
    row = summaries[0]
    assert row["symbol"] == "DEMO"
    assert row["evaluated_predictions"] == 1
    assert row["first_prediction_date"] == "2026-01-02"
    assert row["last_prediction_date"] == "2026-01-02"
    assert row["mae"] == 1
    assert row["mape_pct"] == round(1 / 103 * 100, 4)
    assert row["directional_accuracy_pct"] == 100
    # Persistence baseline: close on the prediction date (100) vs actual (103).
    assert row["baseline_mae"] == 3
    assert row["baseline_mape_pct"] == round(3 / 103 * 100, 4)
    assert row["improvement_vs_persistence_pct"] == round(2 / 3 * 100, 4)


def test_public_accuracy_ignores_unevaluated_predictions() -> None:
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)

    with Session(engine) as session:
        predictions = PredictionRepository(session)
        predictions.add(
            user_id=None,
            symbol="DEMO",
            prediction_date=date(2026, 1, 2),
            predicted_close=104,
            expected_change_pct=4,
            model="test-model",
            cached=False,
        )

        assert predictions.public_accuracy() == []



def test_public_accuracy_excludes_the_demo_account_by_default() -> None:
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)

    with Session(engine) as session:
        users = UserRepository(session)
        demo = users.create(
            User(email="reviewer@stocksense.app", password_hash="x")
        )
        real = users.create(User(email="person@example.com", password_hash="x"))
        market = MarketDataRepository(session)
        market.upsert_many(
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

        real_rows = predictions.public_accuracy(
            demo_email="reviewer@stocksense.app"
        )
        demo_rows = predictions.public_accuracy(
            scope="demo", demo_email="reviewer@stocksense.app"
        )
        all_rows = predictions.public_accuracy(
            scope="all", demo_email="reviewer@stocksense.app"
        )
        attribution = predictions.accuracy_attribution(
            "reviewer@stocksense.app"
        )

    assert sum(row["evaluated_predictions"] for row in real_rows) == 1
    assert real_rows[0]["mae"] == 2
    assert sum(row["evaluated_predictions"] for row in demo_rows) == 1
    assert demo_rows[0]["mae"] == 1
    assert sum(row["evaluated_predictions"] for row in all_rows) == 2
    assert attribution == {
        "scored_total": 2,
        "demo_account": 1,
        "unattributed": 0,
        "real_accounts": 1,
    }
def test_add_does_not_store_the_same_forecast_twice() -> None:
    """A forecast served twice is one forecast: the second request returns the
    stored row instead of writing a duplicate that would be scored again."""
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)

    with Session(engine) as session:
        repository = PredictionRepository(session)
        first = repository.add(
            user_id=None,
            symbol="DEMO",
            prediction_date=date(2026, 1, 2),
            predicted_close=104.0,
            expected_change_pct=0.0,
            model="test-model",
            cached=False,
        )
        again = repository.add(
            user_id=None,
            symbol="DEMO",
            prediction_date=date(2026, 1, 2),
            predicted_close=104.0,
            expected_change_pct=0.0,
            model="test-model",
            cached=False,
        )
        assert again.id == first.id
        assert session.query(PredictionRecord).count() == 1

        # A genuinely different forecast for the same session is still stored.
        different = repository.add(
            user_id=None,
            symbol="DEMO",
            prediction_date=date(2026, 1, 2),
            predicted_close=105.5,
            expected_change_pct=1.0,
            model="test-model",
            cached=False,
        )
        assert different.id != first.id
        assert session.query(PredictionRecord).count() == 2
