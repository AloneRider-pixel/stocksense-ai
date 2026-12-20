"""Precious-metals and FX data with graceful degradation.

Primary source is Twelve Data (symbol form "XAU/USD", "USD/INR") when an API
key is configured: reliable and documented for forex and precious metals on
the free plan. Without a key, or when Twelve Data errors, fall back to
Yahoo Finance, which is unofficial and rate-limited but needs no key. The
Yahoo metals tickers are COMEX futures ("GC=F", "SI=F") because the spot
tickers ("XAUUSD=X", "XAGUSD=X") frequently return no data; FX uses the
spot tickers ("USDINR=X"), which work. Bars may be delayed or indicative
either way; these are not exchange-traded Indian contracts (no MCX) and
not executable FX prices.
"""

from __future__ import annotations

from dataclasses import replace

from app.core.config import settings
from app.market_data.base import MarketBar, drop_incomplete_bars
from app.market_data.sessions import drop_non_session_bars
from app.market_data.symbols import describe_symbol
from app.market_data.twelve_data import TwelveDataError, TwelveDataProvider
from app.market_data.yfinance_provider import YFinanceError, YFinanceNSEProvider

# display symbol -> (Twelve Data symbol, Yahoo Finance symbol)
METALS_FX_SYMBOLS: dict[str, tuple[str, str]] = {
    "GOLD": ("XAU/USD", "GC=F"),
    "SILVER": ("XAG/USD", "SI=F"),
    "USDINR": ("USD/INR", "USDINR=X"),
    "EURINR": ("EUR/INR", "EURINR=X"),
    "GBPINR": ("GBP/INR", "GBPINR=X"),
}


# Fetch a few extra bars: the newest ones may be dropped as not final, and the caller still wants `limit`.
_HOLD_BACK_BARS = 3


def _request_size(limit: int) -> int:
    """Rows to ask the vendor for when some will be dropped.

    Unfinished bars and weekend stub bars are both discarded, and the vendor
    returns roughly two stub bars per week, so a request for `limit` rows would
    otherwise come back short.
    """
    return int((limit + _HOLD_BACK_BARS) * 7 / 5) + 2


class MetalsFXProvider:
    name = "metals_fx"

    def __init__(self) -> None:
        self._twelve_data = TwelveDataProvider()
        self._yfinance = YFinanceNSEProvider()

    def history(self, symbol: str, limit: int = 100) -> list[MarketBar]:
        normalized = symbol.strip().upper()
        if normalized not in METALS_FX_SYMBOLS:
            raise YFinanceError(f"Unknown metals/FX symbol: {symbol}")
        td_symbol, yf_symbol = METALS_FX_SYMBOLS[normalized]

        request = _request_size(limit)
        if settings.twelve_data_api_key:
            try:
                bars = self._twelve_data.history(td_symbol, limit=request)
                return self._final_only([self._as_display_symbol(bar, normalized) for bar in bars], normalized)[-limit:]
            except (TwelveDataError, YFinanceError):
                pass  # fall through to Yahoo (also when every Twelve Data bar is still unfinished)

        bars = self._yfinance.history(yf_symbol, limit=request)
        return self._final_only([self._as_display_symbol(bar, normalized) for bar in bars], normalized)[-limit:]

    @staticmethod
    def _final_only(bars: list[MarketBar], display_symbol: str) -> list[MarketBar]:
        """Spot metals/FX trade around the clock: the current UTC date's bar is still forming."""
        info = describe_symbol(display_symbol)
        kept = drop_incomplete_bars(bars, exchange=info.exchange, timezone_name=info.timezone)
        # The vendor also dates a bar on every weekend UTC day; those are stubs around the
        # Friday close and the Sunday reopen, not sessions, so they never reach storage.
        kept = drop_non_session_bars(kept, asset_class=info.asset_class)
        if not kept:
            raise YFinanceError(f"No completed daily bars for {display_symbol}")
        return kept

    @staticmethod
    def _as_display_symbol(bar: MarketBar, display_symbol: str) -> MarketBar:
        """Tag bars with the universe display symbol (e.g. GOLD, USDINR).

        Providers return their native symbol ("XAU/USD", "XAUUSD=X"), but
        storage and downstream validation key on the display symbol.
        """
        return replace(bar, symbol=display_symbol)
