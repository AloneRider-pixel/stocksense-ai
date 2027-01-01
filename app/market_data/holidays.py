"""NSE trading-calendar helpers (Asia/Kolkata).

Static holiday lists, one per sourced year. Add a year only from the exchange's
own published list, and cite it where the year is defined; a year with no
sourced list is left uncovered on purpose, and callers fail closed rather than
guessing that a weekday trades. Weekends are always non-trading. Used to label
forecast horizons honestly ("next trading day") rather than pretending every
calendar day is a session.
"""

from __future__ import annotations

from datetime import date, timedelta

NSE_HOLIDAYS_2026: frozenset[date] = frozenset(
    date.fromisoformat(d)
    for d in (
        "2026-01-26",  # Republic Day
        "2026-03-03",  # Holi
        "2026-03-26",  # Ram Navami
        "2026-03-31",  # Mahavir Jayanti
        "2026-04-03",  # Good Friday
        "2026-04-14",  # Dr. Ambedkar Jayanti
        "2026-05-01",  # Maharashtra Day
        "2026-05-28",  # Bakri Id (tentative)
        "2026-06-26",  # Muharram (tentative)
        "2026-08-15",  # Independence Day (Saturday; listed for completeness)
        "2026-09-04",  # Id-e-Milad (tentative)
        "2026-10-02",  # Mahatma Gandhi Jayanti
        "2026-10-20",  # Dussehra (tentative)
        "2026-11-08",  # Diwali (Laxmi Pujan; tentative)
        "2026-11-09",  # Diwali (Balipratipada; tentative)
        "2026-11-24",  # Guru Nanak Jayanti (tentative)
        "2026-12-25",  # Christmas
    )
)

MARKET_TIMEZONE = "Asia/Kolkata"

# Source for 2027: NSE, "Exchange Communications - Holidays for the calendar year
# 2027 - Equities" (https://www.nse.in/resources/exchange-communication-holidays),
# read 2027-01-02. The weekday list and the Muhurat note below are the exchange's
# own words; nothing here is inferred from previous years.
#
# A muhurat session is a real trading session held on a holiday. This module
# models full sessions only, so 29 October 2027 is listed as a holiday and is
# treated as closed: a forecast that would target it is skipped rather than
# labelled with a session time this code cannot represent. Modelling a short
# session is a change to the session model, not to this list.
NSE_HOLIDAYS_2027: frozenset[date] = frozenset(
    date.fromisoformat(d)
    for d in (
        "2027-01-26",  # Republic Day
        "2027-03-10",  # Id-Ul-Fitr (Ramadan Eid)
        "2027-03-22",  # Holi
        "2027-03-26",  # Good Friday
        "2027-04-14",  # Dr. Baba Saheb Ambedkar Jayanti
        "2027-04-15",  # Shri Ram Navami
        "2027-04-19",  # Shri Mahavir Jayanti
        "2027-05-17",  # Bakri Id
        "2027-06-16",  # Muharram
        # Diwali Laxmi Pujan. The exchange's note: "Muhurat Trading will be
        # conducted on Friday, October 29, 2027 on account of Diwali Laxmi
        # Pujan. Timings of Muhurat Trading shall be notified subsequently
        # through a circular." Treated as closed here; see the note above.
        "2027-10-29",
        # Holidays that fall on a Saturday or Sunday, listed for completeness.
        "2027-03-06",  # Mahashivratri (Saturday)
        "2027-05-01",  # Maharashtra Day (Saturday)
        "2027-08-15",  # Independence Day (Sunday)
        "2027-09-04",  # Ganesh Chaturthi (Saturday)
        "2027-10-02",  # Mahatma Gandhi Jayanti (Saturday)
        "2027-10-09",  # Dussehra (Saturday)
        "2027-10-30",  # Diwali-Balipratipada (Saturday)
        "2027-11-14",  # Prakash Gurpurb Sri Guru Nanak Dev (Sunday)
        "2027-12-25",  # Christmas (Saturday)
    )
)

# Years this module has a sourced holiday list for. A year outside this set is
# not "probably fine": the list is the only evidence we have, so callers that
# label future sessions must fail closed instead of assuming a weekday trades.
CALENDAR_YEARS: frozenset[int] = frozenset({2026, 2027})

# One set to ask about a day, so is_trading_day does not have to know which year
# list a date came from.
_HOLIDAYS: frozenset[date] = NSE_HOLIDAYS_2026 | NSE_HOLIDAYS_2027


def calendar_covers(day: date) -> bool:
    """True when the static holiday list actually covers this day's year."""
    return day.year in CALENDAR_YEARS


def is_trading_day(day: date) -> bool:
    """True when the NSE is open on `day` (weekday and not a listed holiday)."""
    return day.weekday() < 5 and day not in _HOLIDAYS


def next_trading_day(day: date) -> date:
    """First trading day strictly after `day`."""
    candidate = day + timedelta(days=1)
    while not is_trading_day(candidate):
        candidate += timedelta(days=1)
    return candidate
