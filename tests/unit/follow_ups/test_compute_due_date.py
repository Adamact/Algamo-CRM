"""`compute_due_date` and `event_class` (#87): pure, no database and no clock."""

from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

import pytest

from crm.calendar import DEFAULT_CALENDAR_CONFIG, CalendarConfig, NonWorkingRange, WorkingCalendar
from crm.calendar.org_calendar import OrgCalendar
from crm.follow_ups.engine import compute_due_date
from crm.follow_ups.models import EventClass, event_class
from crm.follow_ups.settings import FollowUpRules

STOCKHOLM = "Europe/Stockholm"
DEFAULT = OrgCalendar(WorkingCalendar(DEFAULT_CALENDAR_CONFIG), STOCKHOLM)
RULES = FollowUpRules()


def at(year: int, month: int, day: int, hour: int = 10) -> datetime:
    return datetime(year, month, day, hour, tzinfo=ZoneInfo(STOCKHOLM))


def test_defaults_are_four_working_days() -> None:
    # Monday 30 November 2026 -> Friday 4 December.
    assert compute_due_date(at(2026, 11, 30), 1, RULES, DEFAULT) == date(2026, 12, 4)
    assert compute_due_date(at(2026, 12, 4), 2, RULES, DEFAULT) == date(2026, 12, 10)


def test_christmas_and_new_year_are_skipped() -> None:
    # 23 December: julafton, the holidays, the weekend and nyårsafton do not count.
    assert compute_due_date(at(2026, 12, 23), 1, RULES, DEFAULT) == date(2027, 1, 4)


def test_the_first_and_the_later_waits_are_separate_settings() -> None:
    rules = FollowUpRules(first_wait_working_days=2, next_wait_working_days=5)
    assert compute_due_date(at(2026, 11, 30), 1, rules, DEFAULT) == date(2026, 12, 2)
    assert compute_due_date(at(2026, 11, 30), 2, rules, DEFAULT) == date(2026, 12, 7)
    assert compute_due_date(at(2026, 11, 30), 3, rules, DEFAULT) == date(2026, 12, 7)


def test_the_date_is_the_organizations_local_date() -> None:
    # 23:30 UTC on Sunday is already Monday in Stockholm: four working days from Monday.
    late = datetime(2026, 11, 29, 23, 30, tzinfo=UTC)
    assert compute_due_date(late, 1, RULES, DEFAULT) == date(2026, 12, 4)
    assert compute_due_date(late, 1, RULES, OrgCalendar(DEFAULT.calendar, "UTC")) == date(
        2026, 12, 3
    )


def test_the_organizations_own_closed_days_are_skipped() -> None:
    closed = CalendarConfig(
        non_working_ranges=(NonWorkingRange(date(2026, 12, 1), date(2026, 12, 2), "Stängt"),)
    )
    calendar = OrgCalendar(WorkingCalendar(closed), STOCKHOLM)
    assert compute_due_date(at(2026, 11, 30), 1, RULES, calendar) == date(2026, 12, 8)


def test_invalid_input_is_refused() -> None:
    with pytest.raises(ValueError, match="attempt"):
        compute_due_date(at(2026, 11, 30), 0, RULES, DEFAULT)
    with pytest.raises(ValueError, match="timezone-aware"):
        compute_due_date(datetime(2026, 11, 30, 10), 1, RULES, DEFAULT)


@pytest.mark.parametrize(
    ("event_type", "expected"),
    [
        ("sent", EventClass.SENT),
        ("reply", EventClass.REPLY),
        ("auto_reply", EventClass.SIGNAL),
        ("bounce", EventClass.SIGNAL),
        ("received", EventClass.IGNORED),
    ],
)
def test_event_classes(event_type: str, expected: EventClass) -> None:
    assert event_class(event_type) is expected


def test_unknown_event_type_is_refused() -> None:
    with pytest.raises(ValueError, match="unknown outreach event type"):
        event_class("logged_sent")
