"""Swedish working-day calendar (#85): holidays, aftnar, organization rules.

Pure standard-library code: no database, no network, and it never reads the clock
("today" is always an argument). Storage, settings and the calendar API are #86.

    cal = WorkingCalendar(DEFAULT_CALENDAR_CONFIG)
    due = cal.add_working_days(to_org_local_date(sent_at, "Europe/Stockholm"), 4)
"""

from crm.calendar.dates import to_org_local_date
from crm.calendar.holidays_se import (
    AFTON_KEYS,
    MAX_YEAR,
    MIN_YEAR,
    AftonKey,
    Holiday,
    HolidayKind,
    PublicHolidayKey,
    easter_sunday,
    swedish_holidays,
)
from crm.calendar.working import (
    DEFAULT_AFTON_RULES,
    DEFAULT_CALENDAR_CONFIG,
    CalendarConfig,
    CalendarExhaustedError,
    DayInfo,
    NonWorkingRange,
    NonWorkingReason,
    WorkingCalendar,
)

__all__ = [
    "AFTON_KEYS",
    "DEFAULT_AFTON_RULES",
    "DEFAULT_CALENDAR_CONFIG",
    "MAX_YEAR",
    "MIN_YEAR",
    "AftonKey",
    "CalendarConfig",
    "CalendarExhaustedError",
    "DayInfo",
    "Holiday",
    "HolidayKind",
    "NonWorkingRange",
    "NonWorkingReason",
    "PublicHolidayKey",
    "WorkingCalendar",
    "easter_sunday",
    "swedish_holidays",
    "to_org_local_date",
]
