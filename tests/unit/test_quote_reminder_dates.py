"""When a sent quote's expiry reminder falls due (#121): `valid_until` minus N working days
of the organization's calendar, `valid_until` itself not counted. Pure date arithmetic."""

from datetime import date

import pytest

from crm.calendar.working import (
    DEFAULT_AFTON_RULES,
    CalendarConfig,
    NonWorkingRange,
    WorkingCalendar,
)
from crm.kunder.quote_reminders import latest_valid_until_due, reminder_date

DEFAULT = WorkingCalendar()


def test_christmas_holidays_and_the_weekend_are_skipped() -> None:
    # Tuesday 2027-12-28, N = 3: Monday 27 Dec (1), then 26 Dec (Annandag jul, a Sunday),
    # 25 Dec (Juldagen), 24 Dec (Julafton, non-working by default) are skipped, Thursday
    # 23 Dec (2) and Wednesday 22 Dec (3).
    assert date(2027, 12, 28).isoweekday() == 2
    assert reminder_date(date(2027, 12, 28), 3, DEFAULT) == date(2027, 12, 22)


def test_valid_until_itself_is_not_counted() -> None:
    # Wednesday 2027-03-10: Tuesday, Monday, then Friday.
    assert reminder_date(date(2027, 3, 10), 1, DEFAULT) == date(2027, 3, 9)
    assert reminder_date(date(2027, 3, 10), 3, DEFAULT) == date(2027, 3, 5)


def test_zero_reminds_on_the_last_valid_day() -> None:
    assert reminder_date(date(2027, 3, 10), 0, DEFAULT) == date(2027, 3, 10)


def test_a_valid_until_on_a_weekend() -> None:
    # Sunday 2027-03-14: Friday is the first working day before it.
    assert reminder_date(date(2027, 3, 14), 1, DEFAULT) == date(2027, 3, 12)


def test_the_organizations_own_calendar_counts() -> None:
    # Julafton as a working day, and the organization's own closed week.
    config = CalendarConfig(
        afton_rules={**DEFAULT_AFTON_RULES, "julafton": "working"},
        non_working_ranges=(NonWorkingRange(date(2027, 12, 20), date(2027, 12, 22), "Stängt"),),
    )
    calendar = WorkingCalendar(config)
    # 27 Dec (1), 24 Dec (2), 23 Dec (3).
    assert reminder_date(date(2027, 12, 28), 3, calendar) == date(2027, 12, 23)
    # 4: back past the closed days to Friday 17 Dec.
    assert reminder_date(date(2027, 12, 28), 4, calendar) == date(2027, 12, 17)


@pytest.mark.parametrize("n", [0, 1, 3, 5])
def test_the_job_window_is_exactly_the_quotes_that_are_due(n: int) -> None:
    today = date(2027, 12, 22)
    latest = latest_valid_until_due(today, n, DEFAULT)
    for offset in range(0, 40):
        valid_until = date.fromordinal(today.toordinal() + offset)
        due = reminder_date(valid_until, n, DEFAULT) <= today
        assert due == (valid_until <= latest), (n, valid_until)
