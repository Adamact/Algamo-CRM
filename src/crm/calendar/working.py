"""Working days for an organization: weekdays, Swedish holidays, aftnar and its own
non-working ranges (e.g. "Industrisemester"). Pure functions on `date` values; "today" is
always an argument (the follow-up engine passes the org-local date, see dates.py).
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from types import MappingProxyType
from typing import Literal

from crm.calendar.holidays_se import AFTON_KEYS, AftonKey, holidays_by_date

AftonRule = Literal["working", "non_working"]
ReasonKind = Literal["weekend", "holiday", "afton", "org"]

# Longest run of non-working days `add_working_days` walks through before giving up: a
# misconfigured organization must never hang a request or a worker job.
MAX_CONSECUTIVE_NON_WORKING = 366
MAX_DAYS_PER_CALL = 400


class CalendarExhaustedError(RuntimeError):
    """No working day within MAX_CONSECUTIVE_NON_WORKING days (misconfigured calendar)."""


def _require_date(value: object, name: str = "date") -> date:
    # datetime is a subclass of date; an instant must go through to_org_local_date first.
    if isinstance(value, datetime):
        raise ValueError(f"{name} must be a date, not a datetime (use to_org_local_date)")
    if not isinstance(value, date):
        raise TypeError(f"{name} must be a datetime.date")
    return value


@dataclass(frozen=True)
class NonWorkingRange:
    start: date
    end: date  # inclusive
    label: str

    def __post_init__(self) -> None:
        _require_date(self.start, "start")
        _require_date(self.end, "end")
        if self.end < self.start:
            raise ValueError("a non-working range ends before it starts")

    def contains(self, day: date) -> bool:
        return self.start <= day <= self.end


DEFAULT_AFTON_RULES: Mapping[AftonKey, AftonRule] = MappingProxyType(
    {
        "trettondagsafton": "working",
        "valborgsmassoafton": "working",
        "midsommarafton": "non_working",
        "allhelgonaafton": "working",
        "julafton": "non_working",
        "nyarsafton": "non_working",
    }
)


@dataclass(frozen=True)
class CalendarConfig:
    # ISO weekdays: 1 = Monday … 7 = Sunday.
    working_weekdays: frozenset[int] = frozenset({1, 2, 3, 4, 5})
    afton_rules: Mapping[AftonKey, AftonRule] = field(default_factory=lambda: DEFAULT_AFTON_RULES)
    non_working_ranges: tuple[NonWorkingRange, ...] = ()

    def __post_init__(self) -> None:
        if not self.working_weekdays:
            raise ValueError("working_weekdays is empty: no day could ever be a working day")
        if not self.working_weekdays <= frozenset(range(1, 8)):
            raise ValueError("working_weekdays are ISO weekdays 1-7")
        unknown = set(self.afton_rules) - set(AFTON_KEYS)
        if unknown:
            raise ValueError(f"unknown afton keys: {sorted(unknown)}")


DEFAULT_CALENDAR_CONFIG = CalendarConfig()


@dataclass(frozen=True)
class NonWorkingReason:
    kind: ReasonKind
    key: str | None = None  # holiday or afton key, for the catalogue name
    label: str | None = None  # the organization's own label for `org`


@dataclass(frozen=True)
class DayInfo:
    date: date
    is_working: bool
    reason: NonWorkingReason | None


class WorkingCalendar:
    def __init__(self, config: CalendarConfig = DEFAULT_CALENDAR_CONFIG) -> None:
        self.config = config

    def reason_for_non_working(self, day: date) -> NonWorkingReason | None:
        """Why `day` is not a working day, or None if it is one. A holiday or a
        non-working afton is named even on a weekend (for tooltips such as "Julafton")."""
        _require_date(day)
        holiday = holidays_by_date(day.year).get(day)
        if holiday is not None:
            if holiday.kind == "public":
                return NonWorkingReason("holiday", key=holiday.key)
            rule = self.config.afton_rules.get(holiday.key, "working")  # type: ignore[call-overload]
            if rule == "non_working":
                return NonWorkingReason("afton", key=holiday.key)
        for non_working in self.config.non_working_ranges:
            if non_working.contains(day):
                return NonWorkingReason("org", label=non_working.label)
        if day.isoweekday() not in self.config.working_weekdays:
            return NonWorkingReason("weekend")
        return None

    def is_working_day(self, day: date) -> bool:
        return self.reason_for_non_working(day) is None

    def add_working_days(self, day: date, n: int) -> date:
        """The n-th working day strictly after `day` (n >= 1)."""
        _require_date(day)
        if n < 1:
            raise ValueError("n must be at least 1")
        current, found, idle = day, 0, 0
        while found < n:
            current += timedelta(days=1)
            if self.is_working_day(current):
                found += 1
                idle = 0
            else:
                idle += 1
                if idle > MAX_CONSECUTIVE_NON_WORKING:
                    raise CalendarExhaustedError(
                        f"no working day within {MAX_CONSECUTIVE_NON_WORKING} days after {day}"
                    )
        return current

    def subtract_working_days(self, day: date, n: int) -> date:
        """The n-th working day strictly before `day` (n >= 1); `day` itself never counts."""
        _require_date(day)
        if n < 1:
            raise ValueError("n must be at least 1")
        current, found, idle = day, 0, 0
        while found < n:
            current -= timedelta(days=1)
            if self.is_working_day(current):
                found += 1
                idle = 0
            else:
                idle += 1
                if idle > MAX_CONSECUTIVE_NON_WORKING:
                    raise CalendarExhaustedError(
                        f"no working day within {MAX_CONSECUTIVE_NON_WORKING} days before {day}"
                    )
        return current

    def next_working_day(self, day: date) -> date:
        """The first working day strictly after `day`."""
        return self.add_working_days(day, 1)

    def working_days_between(self, start: date, end: date) -> int:
        """Working days in (start, end]; 0 when end <= start."""
        _require_date(start, "start")
        _require_date(end, "end")
        count, current = 0, start
        while current < end:
            current += timedelta(days=1)
            count += self.is_working_day(current)
        return count

    def working_days_between_each(self, pairs: Sequence[tuple[date, date]]) -> list[int]:
        """working_days_between(start, end) for each pair, in one pass over the days they
        span rather than one per pair: the dashboard's median measures thousands of pairs."""
        for start, end in pairs:
            _require_date(start, "start")
            _require_date(end, "end")
        if not pairs:
            return []
        first = min(start for start, _ in pairs)
        last = max(end for _, end in pairs)
        # cumulative[i]: working days in (first, first + i days].
        cumulative, count = [0], 0
        for offset in range(1, (last - first).days + 1):
            count += self.is_working_day(first + timedelta(days=offset))
            cumulative.append(count)
        return [
            max(cumulative[(end - first).days] - cumulative[(start - first).days], 0)
            for start, end in pairs
        ]

    def days(self, start: date, end: date) -> list[DayInfo]:
        """Every day from start to end inclusive (at most MAX_DAYS_PER_CALL), for pickers."""
        _require_date(start, "start")
        _require_date(end, "end")
        if end < start:
            raise ValueError("end is before start")
        total = (end - start).days + 1
        if total > MAX_DAYS_PER_CALL:
            raise ValueError(f"at most {MAX_DAYS_PER_CALL} days per call")
        result = []
        for offset in range(total):
            day = start + timedelta(days=offset)
            reason = self.reason_for_non_working(day)
            result.append(DayInfo(date=day, is_working=reason is None, reason=reason))
        return result
