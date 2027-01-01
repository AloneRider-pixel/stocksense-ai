"""The loop's freshness guard must agree with the NSE calendar, not with a weekday guess."""
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from scripts.expected_session import newest_expected_session

IST = ZoneInfo("Asia/Kolkata")


def test_after_close_on_a_trading_day_expects_that_day():
    assert newest_expected_session(datetime(2026, 12, 28, 18, 0, tzinfo=IST)).isoformat() == "2026-12-28"


def test_before_the_close_still_expects_the_previous_session():
    assert newest_expected_session(datetime(2026, 12, 28, 10, 0, tzinfo=IST)).isoformat() == "2026-12-24"


def test_a_listed_holiday_falls_back_to_the_session_before_it():
    # 25 Dec 2026 is Christmas on the NSE calendar.
    assert newest_expected_session(datetime(2026, 12, 25, 18, 0, tzinfo=IST)).isoformat() == "2026-12-24"


def test_a_weekend_falls_back_to_friday():
    assert newest_expected_session(datetime(2026, 12, 27, 18, 0, tzinfo=IST)).isoformat() == "2026-12-24"


def test_a_year_without_a_sourced_calendar_fails_closed():
    # 2026 and 2027 are sourced from the exchange's published lists; 2028 is not,
    # and an unsourced year must fail closed rather than guess that a weekday trades.
    with pytest.raises(SystemExit):
        newest_expected_session(datetime(2028, 1, 5, 18, 0, tzinfo=IST))


def test_a_sourced_2027_weekday_expects_that_day():
    assert newest_expected_session(datetime(2027, 1, 5, 18, 0, tzinfo=IST)).isoformat() == "2027-01-05"


def test_a_listed_2027_holiday_falls_back_to_the_session_before_it():
    # 26 January 2027 is Republic Day on the exchange's 2027 list.
    assert newest_expected_session(datetime(2027, 1, 26, 18, 0, tzinfo=IST)).isoformat() == "2027-01-25"


def test_naive_timestamps_are_refused():
    with pytest.raises(ValueError):
        newest_expected_session(datetime(2026, 12, 28, 18, 0))
