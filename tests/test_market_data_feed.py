"""One interface for the data source, so a licensed feed is configuration."""

from __future__ import annotations

import pytest

from app.market_data.base import MarketBar
from app.market_data.feed import (
    CurrentFeed,
    FeedNotConfigured,
    KiteConnectFeed,
    TrueDataFeed,
    available_feeds,
    get_feed,
)


def test_default_feed_is_the_current_provider_chain():
    feed = get_feed()
    assert isinstance(feed, CurrentFeed)
    assert feed.public_display_cleared is False


def test_current_feed_asks_the_provider_chain(monkeypatch):
    calls = []

    class _Provider:
        def history(self, symbol, limit=100):
            calls.append((symbol, limit))
            return [MarketBar(date="2026-12-11", symbol=symbol, open=1.0, high=1.0, low=1.0, close=1.0, volume=0)]

    monkeypatch.setattr("app.market_data.feed.get_provider_for_symbol", lambda symbol: _Provider())
    bars = CurrentFeed().history("RELIANCE", limit=5)
    assert calls == [("RELIANCE", 5)]
    assert bars[0].symbol == "RELIANCE"


def test_licensed_feeds_refuse_without_credentials_and_say_what_is_missing():
    with pytest.raises(FeedNotConfigured) as kite:
        KiteConnectFeed().history("RELIANCE")
    assert "KITE_API_KEY" in str(kite.value)

    with pytest.raises(FeedNotConfigured) as truedata:
        TrueDataFeed().history("RELIANCE")
    assert "TRUEDATA_USERNAME" in str(truedata.value)


def test_a_licensed_feed_never_falls_back_to_the_unlicensed_source(monkeypatch):
    def _boom(_symbol):
        raise AssertionError("a licensed feed must not touch the unlicensed provider chain")

    monkeypatch.setattr("app.market_data.feed.get_provider_for_symbol", _boom)
    with pytest.raises(FeedNotConfigured):
        get_feed("kite_connect").history("RELIANCE")


def test_unknown_feed_name_is_a_configuration_error():
    with pytest.raises(FeedNotConfigured) as exc:
        get_feed("bloomberg")
    assert "known feeds" in str(exc.value)
    assert "kite_connect" in available_feeds() and "current" in available_feeds()
