"""A renamed exchange symbol, and a provider failure that is not a 500."""

from __future__ import annotations

from app.api import routes as api_routes
from app.core.config import settings
from app.market_data.symbols import lookup_symbol
from app.market_data.yfinance_provider import YFinanceError


def test_tmpv_is_registered_and_the_old_symbol_is_not():
    """NSE circular NSE/CML/70875 renamed TATAMOTORS to TMPV on 24 Oct 2025."""
    info = lookup_symbol("TMPV")
    assert info is not None
    assert info.exchange == "NSE"
    assert info.provider_symbol == "TMPV.NS"
    assert lookup_symbol("TATAMOTORS") is None


def test_default_universe_lists_the_current_symbol():
    symbols = settings.market_data_symbols.split(",")
    assert "TMPV" in symbols
    assert "TATAMOTORS" not in symbols


def test_ingest_reports_a_provider_failure_as_502_not_500(client, auth_headers, monkeypatch):
    headers, _ = auth_headers

    class _Broken:
        name = "yfinance_nse"

        def history(self, symbol, limit=100):
            raise YFinanceError(f"No data returned for {symbol}")

    monkeypatch.setattr(api_routes, "get_provider_for_symbol", lambda symbol: _Broken())

    response = client.post("/api/v1/stocks/RELIANCE/ingest", headers=headers)

    assert response.status_code == 502, response.text
    assert response.json()["error"]["code"] == "MARKET_DATA_PROVIDER_ERROR"


def test_provider_error_never_returns_the_vendor_api_key(client, auth_headers, monkeypatch):
    """The error body names the failure, not our credential."""
    from app.market_data.redact import scrub_secrets

    headers, _ = auth_headers
    secret = "0123456789abcdef0123456789abcdef"  # synthetic; never a real credential

    assert secret not in scrub_secrets(
        f"Client error '404 Not Found' for url 'https://api.twelvedata.com/time_series"
        f"?symbol=TATAMOTORS&interval=1day&apikey={secret}'"
    )
    assert "apikey=***" in scrub_secrets(f"https://api.twelvedata.com/time_series?apikey={secret}&interval=1day")
    assert scrub_secrets("no credentials here") == "no credentials here"

    from app.market_data.twelve_data import TwelveDataError

    class _Leaky:
        name = "twelve_data"

        def history(self, symbol, limit=100):
            raise TwelveDataError(
                "Market data request failed: Client error '401 Unauthorized' for url "
                f"'https://api.twelvedata.com/time_series?symbol={symbol}&apikey={secret}'"
            )

    monkeypatch.setattr(api_routes, "get_provider_for_symbol", lambda symbol: _Leaky())

    response = client.post("/api/v1/stocks/RELIANCE/ingest", headers=headers)

    assert response.status_code == 502
    body = response.text
    assert secret not in body, body
    assert "apikey=***" in body
