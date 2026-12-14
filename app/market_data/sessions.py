"""Trading-session guard for stored daily bars.

Spot metals and FX trade around the clock from Monday to Friday. Twelve Data,
the primary source for those symbols, still returns one bar per UTC calendar
day: the "Saturday" bar holds the ticks left after Friday's 22:00 UTC close and
the "Sunday" bar holds the hour after the Sunday-evening reopen. Stored as
ordinary sessions, those stubs made the app report a Saturday as gold's latest
session, measure close-to-close moves across days the market was shut, and feed
stub bars into indicators.

Exchange-traded series (NSE equities, the NIFTY 50 index, US symbols) only ever
come from real sessions, so nothing is dropped for them here. Public holidays
are a separate question and are not modelled by this guard.
"""

from __future__ import annotations

from datetime import date

from app.market_data.base import MarketBar
from app.market_data.symbols import describe_symbol

# Asset classes that trade through the week rather than in one exchange session.
ROLLING_MARKET_ASSET_CLASSES = frozenset({"metal", "currency"})

# Monday is 0, so Saturday and Sunday are 5 and 6.
_WEEKEND = frozenset({5, 6})


def is_session_date(asset_class: str, day: date) -> bool:
    """False for a weekend date on a market that never trades that day."""
    if asset_class not in ROLLING_MARKET_ASSET_CLASSES:
        return True
    return day.weekday() not in _WEEKEND


def drop_non_session_bars(bars: list[MarketBar], *, asset_class: str) -> list[MarketBar]:
    """Drop weekend stub bars from a rolling-market series; leave others untouched."""
    if asset_class not in ROLLING_MARKET_ASSET_CLASSES:
        return bars
    kept = []
    for bar in bars:
        try:
            day = date.fromisoformat(bar.date)
        except ValueError:
            # An unparseable date is not evidence of a session either.
            continue
        if is_session_date(asset_class, day):
            kept.append(bar)
    return kept


def drop_non_session_bars_for_symbol(bars: list[MarketBar], symbol: str) -> list[MarketBar]:
    """Same guard, resolving the asset class from the symbol registry."""
    return drop_non_session_bars(bars, asset_class=describe_symbol(symbol).asset_class)
