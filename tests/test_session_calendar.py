"""Weekend stub bars from the rolling markets (metals, FX) never become sessions."""

from __future__ import annotations

from datetime import date, timedelta

from app.db.repository import MarketDataRepository
from app.market_data.base import MarketBar
from app.market_data.ingestion import MarketDataIngestionService
from app.market_data.metals_fx import MetalsFXProvider, _request_size
from app.market_data.sessions import drop_non_session_bars, is_session_date

WEEKEND_DATES = [date(2026, 12, 12), date(2026, 12, 13), date(2026, 12, 5)]
WEEKDAY_DATES = [date(2026, 12, 11), date(2026, 12, 10), date(2026, 12, 7)]


def _bar(day: date, symbol: str = "GOLD") -> MarketBar:
    return MarketBar(
        date=day.isoformat(), symbol=symbol, open=1.0, high=1.0, low=1.0, close=1.0, volume=0
    )


def test_weekend_is_not_a_session_for_rolling_markets():
    for day in WEEKEND_DATES:
        assert is_session_date("metal", day) is False
        assert is_session_date("currency", day) is False
    for day in WEEKDAY_DATES:
        assert is_session_date("metal", day) is True


def test_exchange_sessions_are_never_filtered():
    # An equity series only ever comes from exchange sessions; leave it alone.
    for day in WEEKEND_DATES + WEEKDAY_DATES:
        assert is_session_date("equity", day) is True
        assert is_session_date("index", day) is True


def test_drop_non_session_bars_keeps_weekdays_only():
    bars = [_bar(day) for day in sorted(WEEKEND_DATES + WEEKDAY_DATES)]
    kept = drop_non_session_bars(bars, asset_class="metal")
    assert [bar.date for bar in kept] == sorted(day.isoformat() for day in WEEKDAY_DATES)
    # A non-rolling asset class is returned untouched.
    assert drop_non_session_bars(bars, asset_class="equity") == bars


def test_metals_provider_drops_vendor_weekend_bars(monkeypatch):
    monkeypatch.setattr("app.core.config.settings.twelve_data_api_key", "k")
    provider = MetalsFXProvider()

    # A month of calendar days: the vendor returns a row for every one of them.
    today = date.today()
    calendar_bars = [_bar(today - timedelta(days=offset)) for offset in range(1, 31)]
    requested: list[int] = []
    monkeypatch.setattr(
        provider._twelve_data,
        "history",
        lambda symbol, limit: requested.append(limit) or calendar_bars,
    )

    bars = provider.history("GOLD", limit=10)

    assert bars, "the provider must still return usable sessions"
    assert all(date.fromisoformat(bar.date).weekday() < 5 for bar in bars)
    assert len(bars) <= 10
    # Extra rows are requested because unfinished bars and weekend stubs are dropped.
    assert requested == [_request_size(10)]


def test_ingestion_does_not_store_weekend_bars():
    class FakeProvider:
        name = "metals_fx"

        def history(self, symbol, limit=100):
            return [_bar(day, symbol) for day in sorted(WEEKEND_DATES + WEEKDAY_DATES)]

    class FakeRepository:
        def __init__(self):
            self.payloads: list[dict] = []

        def upsert_many(self, bars):
            self.payloads.extend(bars)
            return len(bars)

    repository = FakeRepository()
    service = MarketDataIngestionService(FakeProvider(), repository)

    result = service.ingest("GOLD", limit=10)

    stored = sorted(payload["date"].isoformat() for payload in repository.payloads)
    assert stored == sorted(day.isoformat() for day in WEEKDAY_DATES)
    assert result["fetched"] == len(WEEKDAY_DATES)


def test_repository_refuses_weekend_bars_for_rolling_symbols():
    class RecordingSession:
        """Enough of a Session for the guard: no rows exist yet, nothing is committed."""

        def __init__(self):
            self.added: list[object] = []

        def scalars(self, *_args, **_kwargs):
            class _Empty:
                def all(self_inner):
                    return []

            return _Empty()

        def add(self, row):
            self.added.append(row)

        def commit(self):
            return None

        def refresh(self, _row):
            return None

    session = RecordingSession()
    repository = MarketDataRepository(session)

    written = repository.upsert_many(
        [
            {
                "date": day,
                "symbol": "GOLD",
                "open": 1.0,
                "high": 1.0,
                "low": 1.0,
                "close": 1.0,
                "volume": 0,
                "source_provider": "metals_fx",
            }
            for day in sorted(WEEKEND_DATES + WEEKDAY_DATES)
        ]
    )

    assert written == len(WEEKDAY_DATES)
    assert sorted(row.date.isoformat() for row in session.added) == sorted(
        day.isoformat() for day in WEEKDAY_DATES
    )
