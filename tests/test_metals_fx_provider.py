"""Metals/FX provider: Yahoo Finance only, after the Twelve Data path was removed."""

from __future__ import annotations

from app.market_data.base import MarketBar
from app.market_data.factory import get_provider_for_symbol
from app.market_data.metals_fx import METALS_FX_SYMBOLS, MetalsFXProvider
from app.market_data.yfinance_provider import YFinanceNSEProvider


def _bar(symbol):
    return [
        MarketBar(
            date="2026-10-21", symbol=symbol, open=1.0, high=1.0, low=1.0,
            close=1.0, volume=0,
        )
    ]


def test_registry_routes_metals_and_fx_to_chain():
    for symbol in METALS_FX_SYMBOLS:
        assert isinstance(get_provider_for_symbol(symbol), MetalsFXProvider)


def test_yahoo_symbol_mapping():
    # Metals use the COMEX futures ticker because the spot tickers return no data.
    assert METALS_FX_SYMBOLS["GOLD"] == "GC=F"
    assert METALS_FX_SYMBOLS["SILVER"] == "SI=F"
    assert METALS_FX_SYMBOLS["USDINR"] == "USDINR=X"


def test_reads_from_yahoo(monkeypatch):
    provider = MetalsFXProvider()
    calls = []
    monkeypatch.setattr(
        provider._yfinance, "history", lambda s, limit: calls.append(s) or _bar(s)
    )
    provider.history("EURINR", limit=5)
    assert calls == ["EURINR=X"]


def test_unknown_symbol_rejected():
    provider = MetalsFXProvider()
    try:
        provider.history("PLATINUM", limit=5)
    except Exception as exc:
        assert "Unknown metals/FX" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("expected rejection")


def test_yfinance_class_still_serves_nse():
    assert isinstance(get_provider_for_symbol("RELIANCE"), YFinanceNSEProvider)
