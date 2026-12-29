"""Print the newest NSE session whose daily bar should exist by now.

The daily forecast loop compares this against the newest bar its symbols actually
have. Without it a run that writes nothing because the feed has stopped looks the
same as a run with nothing to do, and exits green while the product goes stale.

Holidays come from app/market_data/holidays.py, the repo's own NSE calendar; a
year that list does not cover fails closed rather than assuming a weekday trades.

Usage: python scripts/expected_session.py [--now 2026-12-29T05:00:00+05:30]
"""
from __future__ import annotations

import argparse
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

# Run as a script from the repo root: put the repo on the path so the calendar
# import is the app's own module rather than a copy of it.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.market_data.holidays import MARKET_TIMEZONE, calendar_covers, is_trading_day  # noqa: E402

# The 15:30 IST close leaves the day's bar open until the exchange settles it;
# a session counts as expected from 16:00 IST.
SETTLED_HOUR = 16
# How far back to walk before giving up on finding a session.
LOOKBACK_DAYS = 20


def newest_expected_session(now: datetime) -> date:
    """The newest session that should have a settled daily bar at `now`."""
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    local = now.astimezone(ZoneInfo(MARKET_TIMEZONE))
    day = local.date()
    if local.hour < SETTLED_HOUR:
        day -= timedelta(days=1)
    for _ in range(LOOKBACK_DAYS):
        if not calendar_covers(day):
            raise SystemExit(
                f"no sourced NSE calendar for {day.year}: "
                "add it to app/market_data/holidays.py before trusting a session"
            )
        if is_trading_day(day):
            return day
        day -= timedelta(days=1)
    raise SystemExit(f"no trading session found in the {LOOKBACK_DAYS} days before {local.date()}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--now", help="ISO timestamp to evaluate instead of the current time")
    args = parser.parse_args()
    now = datetime.fromisoformat(args.now) if args.now else datetime.now(ZoneInfo(MARKET_TIMEZONE))
    print(newest_expected_session(now).isoformat())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
