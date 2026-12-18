"""One interface for where daily bars come from.

The product must be able to change its market-data source without a rewrite,
because the current source is not licensed for public display and a licensed one
is a decision, not an engineering project. Everything above this module asks for
bars; only the implementation below knows who serves them.

Selection is configuration: `MARKET_DATA_FEED` names the feed. `current` is the
existing provider chain (Yahoo via yfinance for NSE, Twelve Data or Yahoo for
metals/FX). The licensed feeds are declared here and refuse to serve until they
are configured, with a typed error rather than a silent fallback: a paid product
must never quietly answer from an unlicensed source because a key was missing.
"""

from __future__ import annotations

from typing import Protocol

from app.core.config import settings
from app.market_data.base import MarketBar
from app.market_data.factory import get_provider_for_symbol


class FeedNotConfigured(RuntimeError):
    """The selected feed needs credentials or an entitlement that is not present."""


class MarketDataFeed(Protocol):
    """What the rest of the app is allowed to know about a data source."""

    name: str
    #: Whether this feed's licence covers showing its prices to the public.
    public_display_cleared: bool

    def history(self, symbol: str, limit: int = 100) -> list[MarketBar]:
        ...


class CurrentFeed:
    """The provider chain in use today: Yahoo for NSE, Twelve Data or Yahoo for metals/FX."""

    name = "current"
    public_display_cleared = False

    def history(self, symbol: str, limit: int = 100) -> list[MarketBar]:
        return get_provider_for_symbol(symbol).history(symbol, limit=limit)


class KiteConnectFeed:
    """Zerodha Kite Connect. Needs an API key, a per-user access token and the paid plan.

    Deliberately unimplemented: wiring it before the account exists would be a
    placeholder pretending to be a feature. What it needs is fixed, so turning it
    on is credentials plus the request call.
    """

    name = "kite_connect"
    public_display_cleared = True  # licensed feed, subject to Zerodha's terms

    def __init__(self) -> None:
        self.api_key = getattr(settings, "kite_api_key", "")
        self.access_token = getattr(settings, "kite_access_token", "")

    def history(self, symbol: str, limit: int = 100) -> list[MarketBar]:
        if not (self.api_key and self.access_token):
            raise FeedNotConfigured(
                "Kite Connect needs KITE_API_KEY and KITE_ACCESS_TOKEN, and an active "
                "Kite Connect subscription. No request was made."
            )
        raise FeedNotConfigured(
            "Kite Connect is selected but its history request is not implemented yet."
        )


class TrueDataFeed:
    """TrueData, an authorised NSE/BSE/MCX vendor. Needs a subscription and API approval."""

    name = "truedata"
    public_display_cleared = True  # licensed vendor, subject to its terms

    def __init__(self) -> None:
        self.username = getattr(settings, "truedata_username", "")
        self.password = getattr(settings, "truedata_password", "")

    def history(self, symbol: str, limit: int = 100) -> list[MarketBar]:
        if not (self.username and self.password):
            raise FeedNotConfigured(
                "TrueData needs TRUEDATA_USERNAME and TRUEDATA_PASSWORD and an approved "
                "API subscription. No request was made."
            )
        raise FeedNotConfigured(
            "TrueData is selected but its history request is not implemented yet."
        )


_FEEDS: dict[str, type] = {
    "current": CurrentFeed,
    "kite_connect": KiteConnectFeed,
    "truedata": TrueDataFeed,
}


def available_feeds() -> list[str]:
    return sorted(_FEEDS)


def get_feed(name: str | None = None) -> MarketDataFeed:
    """Resolve the configured feed; an unknown name is a configuration error, not a fallback."""
    selected = (name or getattr(settings, "market_data_feed", "current") or "current").strip().lower()
    try:
        return _FEEDS[selected]()
    except KeyError:
        raise FeedNotConfigured(
            f"Unknown MARKET_DATA_FEED {selected!r}; known feeds are {', '.join(available_feeds())}."
        ) from None
