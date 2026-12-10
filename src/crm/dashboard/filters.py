"""The Översikt filter bar (#97), parsed once for every dashboard endpoint.

    pipeline_id   one of the organization's pipelines; default: the default pipeline
                  (else the first). Another organization's id is not found (404).
    owner         all (default), me, or a member's user id (Ansvarig). A user who is not a
                  member matches nothing, like the follow-up queue's owner filter.
    period        this_month (default), last_month, this_quarter, this_year,
                  last_12_months, or custom with `from` and `to` (inclusive dates)

Period boundaries are civil dates in the organization's time zone (the calendar's, as the
follow-up engine uses), never the browser's. `Period.bounds()` turns them into the
half-open instant range `[start 00:00, day after end 00:00)` for timestamptz columns.
"""

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Literal, get_args
from uuid import UUID
from zoneinfo import ZoneInfo

from crm.calendar.dates import to_org_local_date
from crm.calendar.working import WorkingCalendar
from crm.core import clock
from crm.core.errors import ApiError
from crm.follow_ups import engine
from crm.tenant.context import OrgContext
from crm.tenant.tx import Connection

PeriodKey = Literal[
    "this_month", "last_month", "this_quarter", "this_year", "last_12_months", "custom"
]
PERIOD_KEYS: tuple[str, ...] = get_args(PeriodKey)
# A custom period longer than this is refused: ten years of deals is not a dashboard.
MAX_CUSTOM_DAYS = 3660


def invalid(field: str, reason: str = "invalid") -> ApiError:
    return ApiError(422, "invalid_field", details={"field": field, "reason": reason})


@dataclass(frozen=True)
class Period:
    key: str
    start: date  # inclusive
    end: date  # inclusive

    def bounds(self, timezone: str) -> tuple[datetime, datetime]:
        """`[start, end + 1 day)` as instants in the organization's time zone."""
        zone = ZoneInfo(timezone)
        return (
            datetime.combine(self.start, time(0), zone),
            datetime.combine(self.end + timedelta(days=1), time(0), zone),
        )


def _month_end(day: date) -> date:
    first_of_next = (day.replace(day=28) + timedelta(days=4)).replace(day=1)
    return first_of_next - timedelta(days=1)


def period_range(
    key: str, today: date, start: date | None = None, end: date | None = None
) -> Period:
    """The inclusive date range of a period around the organization's `today`."""
    if key == "this_month":
        return Period(key, today.replace(day=1), _month_end(today))
    if key == "last_month":
        last = today.replace(day=1) - timedelta(days=1)
        return Period(key, last.replace(day=1), last)
    if key == "this_quarter":
        first_month = 3 * ((today.month - 1) // 3) + 1
        first = today.replace(month=first_month, day=1)
        return Period(key, first, _month_end(first.replace(month=first_month + 2)))
    if key == "this_year":
        return Period(key, date(today.year, 1, 1), date(today.year, 12, 31))
    if key == "last_12_months":
        # Rolling: the same day a year ago is outside, so 29 Feb falls back to 28 Feb.
        try:
            year_ago = today.replace(year=today.year - 1)
        except ValueError:
            year_ago = today.replace(year=today.year - 1, day=28)
        return Period(key, year_ago + timedelta(days=1), today)
    if key == "custom":
        if start is None:
            raise invalid("from", "required")
        if end is None:
            raise invalid("to", "required")
        if end < start:
            raise invalid("to", "before_from")
        if (end - start).days > MAX_CUSTOM_DAYS:
            raise invalid("to", "too_long")
        return Period(key, start, end)
    raise invalid("period")


def parse_owner(value: str, ctx: OrgContext) -> UUID | None:
    """`all` -> None (everybody), `me` -> the caller, else a user id."""
    if value == "all":
        return None
    if value == "me":
        me: UUID = ctx.user.id
        return me
    try:
        return UUID(value)
    except ValueError:
        raise invalid("owner") from None


@dataclass(frozen=True)
class FilterParams:
    """The raw query parameters, as the endpoints receive them."""

    pipeline_id: UUID | None = None
    owner: str = "all"
    period: str = "this_month"
    start: date | None = None
    end: date | None = None


@dataclass(frozen=True)
class DashboardFilters:
    pipeline_id: UUID | None
    # None: everybody's records ("Alla").
    owner: UUID | None
    period: Period
    # The organization's date and calendar (working days for the overdue ages).
    today: date
    timezone: str
    calendar: WorkingCalendar


async def parse_filters(
    conn: Connection, ctx: OrgContext, params: FilterParams
) -> DashboardFilters:
    """Validate the filter bar once; every dashboard query takes the result."""
    if params.period not in PERIOD_KEYS:
        raise invalid("period")
    org_calendar = await engine.org_calendar_at(conn, ctx.org.id, clock.now())
    today = to_org_local_date(clock.now(), org_calendar.timezone)
    return DashboardFilters(
        pipeline_id=params.pipeline_id,
        owner=parse_owner(params.owner, ctx),
        period=period_range(params.period, today, params.start, params.end),
        today=today,
        timezone=org_calendar.timezone,
        calendar=org_calendar.calendar,
    )
