"""Precious-metals and FX data from Yahoo Finance only.

Metals and FX come from Yahoo Finance: COMEX futures tickers for the metals
("GC=F", "SI=F") because Yahoo's spot tickers ("XAUUSD=X", "XAGUSD=X") often
return nothing, and spot tickers for FX ("USDINR=X"). This replaced a Twelve
Data primary path: that free plan is not licensed for commercial use, so a
paid dependency sat under a product meant to charge, and the fallback it used
anyway was this one. Bars may be delayed or indicative, metals are futures and
not spot, and none of it is an exchange-traded Indian contract (no MCX) or an
executable FX price. The stored tag is still "metals_fx", and the source
description says plainly that the upstream is Yahoo Finance.
"""

from __future__ import annotations

from dataclasses import replace

from app.market_data.base import MarketBar, drop_incomplete_bars
from app.market_data.sessions import drop_non_session_bars
from app.market_data.symbols import describe_symbol
from app.market_data.yfinance_provider import YFinanceError, YFinanceNSEProvider

# display symbol -> Yahoo Finance symbol. Metals use the COMEX futures ticker
# because the spot tickers frequently return no data; FX uses the spot ticker.
METALS_FX_SYMBOLS: dict[str, str] = {
    "GOLD": "GC=F",
    "SILVER": "SI=F",
    "USDINR": "USDINR=X",
    "EURINR": "EURINR=X",
    "GBPINR": "GBPINR=X",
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
        self._yfinance = YFinanceNSEProvider()

    def history(self, symbol: str, limit: int = 100) -> list[MarketBar]:
        normalized = symbol.strip().upper()
        if normalized not in METALS_FX_SYMBOLS:
            raise YFinanceError(f"Unknown metals/FX symbol: {symbol}")
        yf_symbol = METALS_FX_SYMBOLS[normalized]

        request = _request_size(limit)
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
