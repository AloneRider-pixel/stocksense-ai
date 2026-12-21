from __future__ import annotations

import pytest
from dataclasses import replace

from app.market_data.base import MarketBar
from app.market_data.service import MarketDataService


class FakeProvider:
    name = "fake"

    def __init__(self, bars):
        self._bars = bars

    def history(self, symbol, limit=100):
        return list(self._bars)


def make_bar(date, close=100.0, **overrides):
    values = {
        "date": date,
        "symbol": "DEMO",
        "open": close - 1,
        "high": close + 1,
        "low": close - 2,
        "close": close,
        "volume": 1000,
    }
    values.update(overrides)
    return MarketBar(**values)


def test_history_returns_sorted_validated_bars():
    provider = FakeProvider([make_bar("2025-01-03"), make_bar("2025-01-02")])
    service = MarketDataService(provider)

    bars = service.history("demo", limit=10)

    assert [bar.date for bar in bars] == ["2025-01-02", "2025-01-03"]


def test_history_normalizes_symbol_case():
    provider = FakeProvider([make_bar("2025-01-02")])
    service = MarketDataService(provider)

    bars = service.history("  demo  ", limit=10)

    assert len(bars) == 1


def test_history_rejects_blank_symbol():
    service = MarketDataService(FakeProvider([]))

    with pytest.raises(ValueError, match="Symbol is required"):
        service.history("   ")


@pytest.mark.parametrize("limit", [0, 5001])
def test_history_rejects_out_of_range_limit(limit):
    service = MarketDataService(FakeProvider([]))

    with pytest.raises(ValueError, match="limit must be between"):
        service.history("DEMO", limit=limit)


def test_history_returns_empty_when_provider_has_no_bars():
    service = MarketDataService(FakeProvider([]))

    assert service.history("DEMO") == []


def test_history_deduplicates_dates():
    provider = FakeProvider([make_bar("2025-01-02"), make_bar("2025-01-02")])
    service = MarketDataService(provider)

    bars = service.history("DEMO")

    assert len(bars) == 1


def test_history_rejects_mismatched_symbol():
    provider = FakeProvider([make_bar("2025-01-02", symbol="OTHER")])
    service = MarketDataService(provider)

    with pytest.raises(ValueError, match="mismatched symbol"):
        service.history("DEMO")


@pytest.mark.parametrize(
    "overrides, reason",
    [
        ({"close": -5.0, "open": -6.0, "high": -4.0, "low": -7.0}, "non-positive price"),
        ({"high": 50.0}, "invalid high price"),
        ({"low": 500.0, "high": 600.0}, "invalid low price"),
        ({"volume": -1}, "negative volume"),
        ({"close": float("nan")}, "non-finite"),
    ],
)
def test_history_quarantines_one_bad_bar_and_keeps_the_rest(overrides, reason):
    """One inconsistent upstream row must not cost the symbol its whole session."""
    provider = FakeProvider(
        [make_bar("2025-01-02"), make_bar("2025-01-03", **overrides), make_bar("2025-01-06")]
    )
    service = MarketDataService(provider)

    bars, rejections = service.history_with_report("DEMO")

    assert [bar.date for bar in bars] == ["2025-01-02", "2025-01-06"]
    assert len(rejections) == 1
    assert rejections[0]["date"] == "2025-01-03"
    assert reason in rejections[0]["reason"]
    assert service.last_rejections == rejections


def test_history_raises_when_every_bar_is_unusable():
    provider = FakeProvider([make_bar("2025-01-02", low=500.0, high=600.0)])
    service = MarketDataService(provider)

    with pytest.raises(ValueError, match="no usable bars"):
        service.history("DEMO")


def test_history_applies_limit_to_latest_bars():
    provider = FakeProvider(
        [make_bar(f"2025-01-{day:02d}") for day in range(1, 8)]
    )
    service = MarketDataService(provider)

    bars = service.history("DEMO", limit=3)

    assert [bar.date for bar in bars] == ["2025-01-05", "2025-01-06", "2025-01-07"]


@pytest.mark.parametrize("field", ["open", "high", "low", "close", "volume"])
@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf"), True, "100"])
def test_history_rejects_nonfinite_and_mistyped_values(field, value):
    with pytest.raises(ValueError, match="non-finite or non-numeric"):
        MarketDataService(FakeProvider([replace(make_bar("2025-01-02"), **{field: value})])).history("DEMO")


def test_history_rejects_conflicting_duplicate_session():
    with pytest.raises(ValueError, match="conflicting bars"):
        MarketDataService(FakeProvider([make_bar("2025-01-02"), make_bar("2025-01-02", close=101)])).history("DEMO")


@pytest.mark.parametrize("session", ["2025-02-30", "20250102", "not-a-date"])
def test_history_rejects_invalid_session_dates(session):
    with pytest.raises(ValueError, match="invalid session date"):
        MarketDataService(FakeProvider([make_bar(session)])).history("DEMO")


def test_history_rejects_fractional_volume():
    with pytest.raises(ValueError, match="non-integral volume"):
        MarketDataService(FakeProvider([make_bar("2025-01-02", volume=1.5)])).history("DEMO")
