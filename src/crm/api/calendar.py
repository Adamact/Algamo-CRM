"""The organization's working-day calendar for date pickers across the app (#86): snooze,
next follow-up date, task due dates.

GET /api/o/{org_slug}/calendar/days?from=YYYY-MM-DD&to=YYYY-MM-DD   at most 400 days
GET /api/o/{org_slug}/calendar/holidays?year=2026
GET /api/o/{org_slug}/calendar/snooze-dates?due=YYYY-MM-DD   where each snooze preset leads

Without parameters: the next six weeks from today, this year. Reasons are codes
(`weekend`, `holiday` + key, `afton` + key, `org` + the organization's own label); the
frontend names them (R5).
"""

from datetime import date, timedelta
from typing import Annotated, Any
from zoneinfo import ZoneInfo

from fastapi import Query

from crm.calendar import MAX_YEAR, MIN_YEAR, swedish_holidays
from crm.calendar.org_calendar import get_org_calendar
from crm.calendar.working import MAX_DAYS_PER_CALL, NonWorkingReason
from crm.core import clock
from crm.core.errors import ApiError
from crm.follow_ups.actions import snooze_preset_dates
from crm.tenant.context import OrgContext, OrgContextDep
from crm.tenant.endpoints import NO_RECORD_INPUT, org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import org_tx

router = org_router(tags=["calendar"])

OWN_ORG = "reads the caller's own organization's calendar; no record ids as input"
DEFAULT_DAYS = 42


def org_today(ctx: OrgContext) -> date:
    """Today in the organization's time zone."""
    return clock.today(ZoneInfo(ctx.org.time_zone))


def check_supported_date(day: date, field: str) -> None:
    """422 unless `day` is a date the calendar can work with. The holiday tables cover
    MIN_YEAR-MAX_YEAR and callers look a little before and after the day, so the first and
    last year are left as margin; a date near `date.min` or `date.max` would otherwise
    overflow or leave the tables and surface as a 500."""
    if not MIN_YEAR < day.year < MAX_YEAR:
        raise ApiError(422, "date_out_of_range", details={"field": field})


def reason_json(reason: NonWorkingReason | None) -> dict[str, Any] | None:
    if reason is None:
        return None
    return {"kind": reason.kind, "key": reason.key, "label": reason.label}


@org_endpoint(
    router,
    "GET",
    "/calendar/days",
    permission="records.read",
    kind="read",
    isolation=NO_RECORD_INPUT,
    reason=OWN_ORG,
)
async def calendar_days(
    ctx: OrgContextDep,
    start: Annotated[date | None, Query(alias="from")] = None,
    end: Annotated[date | None, Query(alias="to")] = None,
) -> dict[str, Any]:
    start = start or org_today(ctx)
    check_supported_date(start, "from")
    end = end or start + timedelta(days=DEFAULT_DAYS - 1)
    check_supported_date(end, "to")
    if end < start:
        raise ApiError(422, "range_end_before_start")
    if (end - start).days + 1 > MAX_DAYS_PER_CALL:
        raise ApiError(422, "too_many_days")
    async with org_tx(ctx) as conn:
        org_calendar = await get_org_calendar(conn, ctx.org.id, start)
    return {
        "days": [
            {
                "date": day.date.isoformat(),
                "is_working": day.is_working,
                "reason": reason_json(day.reason),
            }
            for day in org_calendar.calendar.days(start, end)
        ]
    }


@org_endpoint(
    router,
    "GET",
    "/calendar/holidays",
    permission="records.read",
    kind="read",
    isolation=NO_RECORD_INPUT,
    reason=OWN_ORG,
)
async def calendar_holidays(
    ctx: OrgContextDep, year: Annotated[int | None, Query(ge=MIN_YEAR, le=MAX_YEAR)] = None
) -> dict[str, Any]:
    year = year or org_today(ctx).year
    async with org_tx(ctx) as conn:
        org_calendar = await get_org_calendar(conn, ctx.org.id, date(year, 7, 1))
    return {
        "year": year,
        "holidays": [
            {
                "date": holiday.date.isoformat(),
                "key": holiday.key,
                "kind": holiday.kind,
                # An afton is a day off only if the organization says so.
                "is_working": org_calendar.calendar.is_working_day(holiday.date),
            }
            for holiday in swedish_holidays(year)
        ],
    }


@org_endpoint(
    router,
    "GET",
    "/calendar/snooze-dates",
    permission="records.read",
    kind="read",
    isolation=NO_RECORD_INPUT,
    reason=OWN_ORG,
)
async def calendar_snooze_dates(
    ctx: OrgContextDep, due: Annotated[date | None, Query()] = None
) -> dict[str, Any]:
    """The date each snooze preset (#91) gives a follow-up due `due`, for the dialog: from
    today when it is overdue or due today, from `due` when it is upcoming (#349)."""
    if due is not None:
        check_supported_date(due, "due")
    async with org_tx(ctx) as conn:
        dates = await snooze_preset_dates(conn, ctx.org.id, due)
    return {preset: day.isoformat() for preset, day in dates.items()}
