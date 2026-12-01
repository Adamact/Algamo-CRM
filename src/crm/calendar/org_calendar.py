"""An organization's working calendar from its stored settings (#86).

    today = clock.today(ZoneInfo(ctx.org.time_zone))  # the caller reads the clock
    org_cal = await get_org_calendar(conn, org_id, today)
    due = org_cal.calendar.add_working_days(today, 4)

The settings live in `org_calendar_settings` (working weekdays, afton rules) and
`org_non_working_days` (the organization's own closed periods, soft-deleted). An
organization without a settings row (created before #86) gets the defaults: reads never
insert (a GET writes nothing, #103); the first save does. The time zone is the
organization's own (`organizations.time_zone`, Allmänt).

Every query filters on organization_id in addition to row-level security (R3). The
library in this package stays free of database code; this module is the storage side.
"""

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any, get_args
from uuid import UUID

from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field, field_validator

from crm.audit.service import log_audit
from crm.calendar.holidays_se import AFTON_KEYS, AftonKey
from crm.calendar.working import (
    DEFAULT_AFTON_RULES,
    AftonRule,
    CalendarConfig,
    NonWorkingRange,
    WorkingCalendar,
)
from crm.core.errors import ApiError
from crm.tenant.context import OrgContext
from crm.tenant.tx import Connection

# Ranges this far around "today" are loaded into the calendar (the engine never looks
# further ahead than a few months; pickers ask for at most 400 days).
RANGE_WINDOW_DAYS = 400
MAX_RANGE_SPAN_DAYS = 92
DEFAULT_WEEKDAYS = (1, 2, 3, 4, 5)
AFTON_RULES: tuple[str, ...] = get_args(AftonRule)


class CalendarSettingsInput(BaseModel):
    """PUT /settings/calendar. `afton_rules` may name only some aftnar; the rest keep
    their stored rule."""

    model_config = ConfigDict(extra="forbid")

    working_weekdays: list[int] = Field(min_length=1, max_length=7)
    afton_rules: dict[str, AftonRule] = Field(default_factory=dict)
    expected_updated_at: datetime | None

    @field_validator("working_weekdays")
    @classmethod
    def _weekdays(cls, value: list[int]) -> list[int]:
        if any(day < 1 or day > 7 for day in value):
            raise ValueError("weekday")
        return sorted(set(value))

    @field_validator("afton_rules")
    @classmethod
    def _aftnar(cls, value: dict[str, AftonRule]) -> dict[str, AftonRule]:
        unknown = set(value) - set(AFTON_KEYS)
        if unknown:
            raise ValueError("afton_key")
        return value


class RangeInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    start_date: date
    end_date: date
    label: str = Field(max_length=200)

    @field_validator("label")
    @classmethod
    def _label(cls, value: str) -> str:
        value = value.strip()
        if not 1 <= len(value) <= 100:
            raise ValueError("label_length")
        return value

    def check(self) -> None:
        """The cross-field rules, as API errors the UI maps to Swedish text."""
        if self.end_date < self.start_date:
            raise ApiError(422, "range_end_before_start")
        if (self.end_date - self.start_date).days > MAX_RANGE_SPAN_DAYS:
            raise ApiError(422, "range_too_long")


@dataclass(frozen=True)
class CalendarSettings:
    id: UUID | None  # None until the organization first saves
    working_weekdays: tuple[int, ...]
    afton_rules: dict[AftonKey, AftonRule]
    time_zone: str
    updated_at: datetime | None
    updated_by_user_id: UUID | None


@dataclass(frozen=True)
class OrgCalendar:
    calendar: WorkingCalendar
    timezone: str


def _rules(stored: Any) -> dict[AftonKey, AftonRule]:
    """Stored rules on top of the defaults; unknown keys and values are ignored."""
    rules: dict[AftonKey, AftonRule] = dict(DEFAULT_AFTON_RULES)
    if isinstance(stored, dict):
        for key, value in stored.items():
            if key in AFTON_KEYS and value in AFTON_RULES:
                rules[key] = value
    return rules


async def calendar_settings(conn: Connection, org_id: UUID) -> CalendarSettings:
    cur = await conn.execute(
        "select o.time_zone, s.id, s.working_weekdays, s.afton_rules, s.updated_at,"
        "       s.updated_by_user_id"
        "  from organizations o"
        "  left join org_calendar_settings s on s.organization_id = o.id"
        " where o.id = %s",
        (org_id,),
    )
    row = await cur.fetchone()
    if row is None:
        raise ApiError(404, "not_found")
    if row["id"] is None:
        return CalendarSettings(None, DEFAULT_WEEKDAYS, _rules(None), row["time_zone"], None, None)
    return CalendarSettings(
        row["id"],
        tuple(sorted(row["working_weekdays"])),
        _rules(row["afton_rules"]),
        row["time_zone"],
        row["updated_at"],
        row["updated_by_user_id"],
    )


async def list_ranges(
    conn: Connection,
    org_id: UUID,
    *,
    include_deleted: bool = False,
    overlapping: tuple[date, date] | None = None,
) -> list[dict[str, Any]]:
    query = (
        "select id, start_date, end_date, label, created_at, updated_at, deleted_at"
        "  from org_non_working_days where organization_id = %s"
    )
    params: list[Any] = [org_id]
    if not include_deleted:
        query += " and deleted_at is null"
    if overlapping is not None:
        query += " and start_date <= %s and end_date >= %s"
        params += [overlapping[1], overlapping[0]]
    query += " order by start_date, end_date, id"
    cur = await conn.execute(query, params)
    return list(await cur.fetchall())


async def get_org_calendar(conn: Connection, org_id: UUID, today: date) -> OrgCalendar:
    """The organization's calendar: its settings plus the live ranges within
    RANGE_WINDOW_DAYS of `today` (the org-local date; like the rest of this package, this
    module never reads the clock)."""
    settings = await calendar_settings(conn, org_id)
    window = (today - timedelta(days=RANGE_WINDOW_DAYS), today + timedelta(days=RANGE_WINDOW_DAYS))
    ranges = await list_ranges(conn, org_id, overlapping=window)
    config = CalendarConfig(
        working_weekdays=frozenset(settings.working_weekdays),
        afton_rules=settings.afton_rules,
        non_working_ranges=tuple(
            NonWorkingRange(r["start_date"], r["end_date"], r["label"]) for r in ranges
        ),
    )
    return OrgCalendar(WorkingCalendar(config), settings.time_zone)


async def insert_default_calendar_settings(
    conn: Connection, org_id: UUID, user_id: UUID | None
) -> bool:
    """The default row (the organization-creation hook, or the first save of an
    organization from before #86). False if the row already existed."""
    cur = await conn.execute(
        "insert into org_calendar_settings"
        " (id, organization_id, created_by_user_id, updated_by_user_id) values (%s, %s, %s, %s)"
        " on conflict (organization_id) do nothing",
        (org_id, org_id, user_id, user_id),
    )
    return cur.rowcount == 1


async def update_calendar_settings(
    conn: Connection, ctx: OrgContext, body: CalendarSettingsInput
) -> CalendarSettings:
    """Save weekdays and afton rules. `expected_updated_at` is the value the form was
    loaded with (None: no row yet); anything else is a stale write: 409, nothing saved."""
    current = await calendar_settings(conn, ctx.org.id)
    rules = {**current.afton_rules, **body.afton_rules}
    weekdays = list(body.working_weekdays)
    expected = body.expected_updated_at
    if current.id is None:
        # The first save of an organization from before #86: the default row first, so the
        # history shows this save as field changes, like every later one. Another first
        # save that got there before us makes this form stale.
        if expected is not None or not await insert_default_calendar_settings(
            conn, ctx.org.id, ctx.user.id
        ):
            raise ApiError(409, "stale_write")
        current = await calendar_settings(conn, ctx.org.id)
        expected = current.updated_at
    elif expected is None:
        raise ApiError(409, "stale_write")
    if weekdays == list(current.working_weekdays) and rules == current.afton_rules:
        return current
    cur = await conn.execute(
        "update org_calendar_settings"
        "   set working_weekdays = %s, afton_rules = %s, updated_by_user_id = %s"
        " where organization_id = %s and updated_at = %s",
        (weekdays, Jsonb(rules), ctx.user.id, ctx.org.id, expected),
    )
    if cur.rowcount == 0:
        raise ApiError(409, "stale_write")
    keys = sorted(
        (["working_weekdays"] if weekdays != list(current.working_weekdays) else [])
        + [f"afton_rules.{k}" for k in rules if rules[k] != current.afton_rules.get(k)]
    )
    await log_audit(
        conn,
        ctx,
        "org.settings_updated",
        target=("organization", ctx.org.id),
        metadata={"section": "calendar", "keys": keys},
    )
    return await calendar_settings(conn, ctx.org.id)


# --- ranges -------------------------------------------------------------------------------


async def _range(
    conn: Connection, org_id: UUID, range_id: UUID, *, deleted: bool | None = False
) -> dict[str, Any]:
    query = (
        "select id, start_date, end_date, label, created_at, updated_at, deleted_at"
        "  from org_non_working_days where organization_id = %s and id = %s"
    )
    if deleted is True:
        query += " and deleted_at is not null"
    elif deleted is False:
        query += " and deleted_at is null"
    cur = await conn.execute(query, (org_id, range_id))
    row = await cur.fetchone()
    if row is None:
        raise ApiError(404, "not_found")
    return dict(row)


async def create_range(conn: Connection, ctx: OrgContext, body: RangeInput) -> dict[str, Any]:
    body.check()
    cur = await conn.execute(
        "insert into org_non_working_days"
        " (organization_id, start_date, end_date, label, created_by_user_id, updated_by_user_id)"
        " values (%s, %s, %s, %s, %s, %s) returning id",
        (ctx.org.id, body.start_date, body.end_date, body.label, ctx.user.id, ctx.user.id),
    )
    row = await cur.fetchone()
    if row is None:  # pragma: no cover - an insert ... returning always returns the row
        raise ApiError(500, "insert_failed")
    return await _range(conn, ctx.org.id, row["id"])


async def update_range(
    conn: Connection, ctx: OrgContext, range_id: UUID, body: RangeInput
) -> dict[str, Any]:
    await _range(conn, ctx.org.id, range_id)
    body.check()
    await conn.execute(
        "update org_non_working_days"
        "   set start_date = %s, end_date = %s, label = %s, updated_by_user_id = %s"
        " where organization_id = %s and id = %s and deleted_at is null",
        (body.start_date, body.end_date, body.label, ctx.user.id, ctx.org.id, range_id),
    )
    return await _range(conn, ctx.org.id, range_id)


async def delete_range(conn: Connection, ctx: OrgContext, range_id: UUID) -> None:
    await _range(conn, ctx.org.id, range_id)
    await conn.execute(
        "update org_non_working_days set deleted_at = now(), deleted_by_user_id = %s,"
        "  updated_by_user_id = %s"
        " where organization_id = %s and id = %s and deleted_at is null",
        (ctx.user.id, ctx.user.id, ctx.org.id, range_id),
    )


async def restore_range(conn: Connection, ctx: OrgContext, range_id: UUID) -> dict[str, Any]:
    await _range(conn, ctx.org.id, range_id, deleted=True)
    await conn.execute(
        "update org_non_working_days set deleted_at = null, deleted_by_user_id = null,"
        "  updated_by_user_id = %s"
        " where organization_id = %s and id = %s and deleted_at is not null",
        (ctx.user.id, ctx.org.id, range_id),
    )
    return await _range(conn, ctx.org.id, range_id)
