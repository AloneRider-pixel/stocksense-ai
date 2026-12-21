from __future__ import annotations

import math
from datetime import date

from app.market_data.base import MarketBar, MarketDataProvider


class MarketDataService:
    def __init__(self, provider: MarketDataProvider) -> None:
        self.provider = provider
        # Bars the provider returned that could not be used, with the reason. A single bad
        # upstream row must not cost the symbol its whole session; the caller reports these.
        self.last_rejections: list[dict[str, str]] = []

    def history(self, symbol: str, limit: int = 100) -> list[MarketBar]:
        bars, _ = self.history_with_report(symbol, limit)
        return bars

    def history_with_report(
        self, symbol: str, limit: int = 100
    ) -> tuple[list[MarketBar], list[dict[str, str]]]:
        """Return the usable bars and the ones dropped, with the reason for each."""
        self.last_rejections = []
        rejections: list[dict[str, str]] = []
        normalized = symbol.strip().upper()
        if not normalized:
            raise ValueError("Symbol is required")
        if not 1 <= limit <= 5000:
            raise ValueError("limit must be between 1 and 5000")

        bars = self.provider.history(normalized, limit)
        bars = sorted(bars, key=lambda bar: bar.date)

        if not bars:
            return [], rejections

        seen_dates: dict[str, MarketBar] = {}
        validated: list[MarketBar] = []

        for bar in bars:
            if bar.symbol.upper() != normalized:
                raise ValueError("Provider returned a mismatched symbol")
            try:
                if date.fromisoformat(bar.date).isoformat() != bar.date:
                    raise ValueError("non-canonical date")
            except (ValueError, TypeError):
                raise ValueError("Provider returned an invalid session date") from None
            if bar.date in seen_dates:
                if bar != seen_dates[bar.date]:
                    raise ValueError("Provider returned conflicting bars for the same session")
                continue
            seen_dates[bar.date] = bar

            # A bar that is present but internally inconsistent is quarantined rather than
            # failing the whole symbol: upstream occasionally emits one bad row next to good
            # ones, and losing a session of prices over it is worse than dropping the row.
            try:
                self._validate_bar_values(bar)
            except ValueError as exc:
                rejections.append({"date": bar.date, "reason": str(exc)})
                continue

            validated.append(bar)

        if not validated:
            reason = rejections[0]["reason"] if rejections else "no bars"
            raise ValueError(
                f"Provider returned no usable bars ({len(rejections)} rejected: {reason})"
            )

        self.last_rejections = rejections
        return validated[-limit:], rejections

    @staticmethod
    def _validate_bar_values(bar: MarketBar) -> None:
        for field in ("open", "high", "low", "close", "volume"):
            value = getattr(bar, field)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                raise ValueError(f"Provider returned a non-finite or non-numeric {field}")
        if int(bar.volume) != bar.volume:
            raise ValueError("Provider returned a non-integral volume")
        if min(bar.open, bar.high, bar.low, bar.close) <= 0:
            raise ValueError("Provider returned a non-positive price")
        if bar.high < max(bar.open, bar.close):
            raise ValueError("Provider returned an invalid high price")
        if bar.low > min(bar.open, bar.close):
            raise ValueError("Provider returned an invalid low price")
        if bar.volume < 0:
            raise ValueError("Provider returned a negative volume")
