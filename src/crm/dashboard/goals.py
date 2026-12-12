"""Mål (#99): an organization's goals and their widgets on Översikt.

A goal is a target for a period ("Sponsring säsong 2026/27", 600 000 kr), optionally for
one pipeline. Its widget shows what was **secured**: won deals closed inside the period,
in the goal's currency, split into the sponsorship contributions (#49) Pengar, Produkter,
Tjänster and Rabatter. A deal without contributions counts its Årsvärde (as the KPI tiles
do, `deals_board.ANNUALIZED`) as Pengar. `include_in_kind = false` counts money only.

"I pipeline" is the open deals of the goal's pipeline(s) that may still close in the
period (an expected close date on or before its end, or none), weighted by the deal's
probability, else its stage's; it is zero once the period has ended.

Deals in another currency are never summed (no FX conversion): they are counted per
currency ("Ej inräknat: 2 affärer i EUR"). Every number is a SQL aggregate over the
caller's organization (an explicit `organization_id` filter on top of RLS); soft-deleted
deals and contributions never count.

Settings (Inställningar → Mål): every member reads, `org.settings.update` writes. "Arkivera"
is the soft delete and "Återställ" its undo; a save carries `expected_updated_at` and a
stale one is a 409 `stale_write`. Field history comes from the table's trigger (R4); each
write also leaves one `goal.*` audit row.
"""

from collections.abc import Mapping
from datetime import date, datetime, time, timedelta
from typing import Any, Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from psycopg import sql
from pydantic import BaseModel, ConfigDict, Field, field_validator

from crm.audit.service import log_audit
from crm.calendar.dates import to_org_local_date
from crm.core import clock
from crm.core.errors import ApiError
from crm.domain.money import MAX_MINOR
from crm.entities.registry import REGISTRY, EntityType, FieldSpec
from crm.follow_ups import engine
from crm.kunder.deals_board import ANNUALIZED
from crm.tenant.context import OrgContext
from crm.tenant.scoped import StaleWriteError, insert_scoped, update_scoped
from crm.tenant.tx import Connection

ENTITY = "org_goal"
TABLE = "org_goals"
NAME_MAX = 100
LATEST = 5

_F = "fields.org_goal"

REGISTRY.register(
    EntityType(
        entity_type=ENTITY,
        table=TABLE,
        label_key="entities.org_goal",
        display_sql="name",
        href_template="/o/{org_slug}/settings/goals",
        fields={
            "name": FieldSpec(f"{_F}.name", "text"),
            "pipeline_id": FieldSpec(f"{_F}.pipeline", "relation", relation_to="pipeline"),
            "period_start": FieldSpec(f"{_F}.period_start", "date"),
            "period_end": FieldSpec(f"{_F}.period_end", "date"),
            "target_amount_minor": FieldSpec(f"{_F}.target_amount", "money_minor"),
            "currency": FieldSpec(f"{_F}.currency", "text"),
            "include_in_kind": FieldSpec(f"{_F}.include_in_kind", "boolean"),
            "show_on_dashboard": FieldSpec(f"{_F}.show_on_dashboard", "boolean"),
        },
        soft_deletable=True,
    )
)


def invalid(field: str, reason: str = "invalid") -> ApiError:
    return ApiError(422, "invalid_field", details={"field": field, "reason": reason})


# --- settings -------------------------------------------------------------------------------


class GoalInput(BaseModel):
    """A create (every required field) or an edit (only the fields sent). Unknown keys
    are refused, an `organization_id` included: the organization is the URL's."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, max_length=1000)
    pipeline_id: UUID | None = None
    period_start: date | None = None
    period_end: date | None = None
    target_amount_minor: int | None = None
    currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    include_in_kind: bool | None = None
    show_on_dashboard: bool | None = None

    @field_validator("name")
    @classmethod
    def _strip(cls, value: str | None) -> str | None:
        return value.strip() if value is not None else None


class GoalPatch(GoalInput):
    expected_updated_at: datetime


REQUIRED = ("name", "period_start", "period_end", "target_amount_minor")


def goal_out(row: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "name": row["name"],
        "pipeline_id": str(row["pipeline_id"]) if row["pipeline_id"] else None,
        "period_start": row["period_start"].isoformat(),
        "period_end": row["period_end"].isoformat(),
        "target_amount_minor": int(row["target_amount_minor"]),
        "currency": row["currency"],
        "include_in_kind": row["include_in_kind"],
        "show_on_dashboard": row["show_on_dashboard"],
        "created_at": row["created_at"].isoformat(),
        "updated_at": row["updated_at"].isoformat(),
        "archived_at": row["deleted_at"].isoformat() if row["deleted_at"] else None,
    }


async def list_goals(
    conn: Connection, ctx: OrgContext, *, include_archived: bool = False
) -> list[dict[str, Any]]:
    cur = await conn.execute(
        "select * from org_goals where organization_id = %s"
        " and (%s or deleted_at is null)"
        " order by deleted_at is not null, period_start desc, name, id",
        (ctx.org.id, include_archived),
    )
    return [dict(row) for row in await cur.fetchall()]


async def _goal(
    conn: Connection, ctx: OrgContext, goal_id: UUID, *, archived: bool = False
) -> dict[str, Any]:
    cur = await conn.execute(
        "select * from org_goals where organization_id = %s and id = %s"
        " and (deleted_at is not null) = %s",
        (ctx.org.id, goal_id, archived),
    )
    row = await cur.fetchone()
    if row is None:
        raise ApiError(404, "not_found")
    return dict(row)


async def _pipeline_currency(conn: Connection, ctx: OrgContext, pipeline_id: UUID) -> str:
    cur = await conn.execute(
        "select currency from pipelines where organization_id = %s and id = %s"
        " and deleted_at is null",
        (ctx.org.id, pipeline_id),
    )
    row = await cur.fetchone()
    if row is None:
        # Another organization's pipeline looks exactly like a missing one.
        raise invalid("pipeline_id", "not_found")
    return str(row["currency"]).strip()


def _check(merged: Mapping[str, Any]) -> None:
    for name in REQUIRED:
        if merged.get(name) is None:
            raise invalid(name, "required")
    if not 1 <= len(merged["name"]) <= NAME_MAX:
        raise invalid("name", "length")
    if merged["period_end"] < merged["period_start"]:
        raise invalid("period_end", "before_start")
    if not 0 < merged["target_amount_minor"] <= MAX_MINOR:
        raise invalid("target_amount_minor", "range")


async def _values(
    conn: Connection,
    ctx: OrgContext,
    body: GoalInput,
    current: Mapping[str, Any] | None,
) -> dict[str, Any]:
    values = body.model_dump(exclude_unset=True, exclude={"expected_updated_at"})
    for flag in ("include_in_kind", "show_on_dashboard"):
        if flag in values and values[flag] is None:
            raise invalid(flag, "required")
    merged = {**(current or {}), **values}
    _check(merged)
    if values.get("pipeline_id") is not None:
        currency = await _pipeline_currency(conn, ctx, values["pipeline_id"])
        # A new goal for one pipeline is in that pipeline's currency unless it says
        # otherwise.
        if current is None and "currency" not in values:
            values["currency"] = currency
    return values


async def create_goal(conn: Connection, ctx: OrgContext, body: GoalInput) -> dict[str, Any]:
    values = await _values(conn, ctx, body, None)
    row = await insert_scoped(conn, ctx, TABLE, values)
    await log_audit(conn, ctx, "goal.created", target=(ENTITY, row["id"]))
    return dict(row)


async def update_goal(
    conn: Connection, ctx: OrgContext, goal_id: UUID, body: GoalPatch
) -> dict[str, Any]:
    current = await _goal(conn, ctx, goal_id)
    values = await _values(conn, ctx, body, current)
    changed = sorted(k for k, v in values.items() if current.get(k) != v)
    try:
        row = await update_scoped(
            conn, ctx, TABLE, goal_id, values, expected_updated_at=body.expected_updated_at
        )
    except StaleWriteError:
        raise ApiError(409, "stale_write") from None
    if row is None:
        raise ApiError(404, "not_found")
    if changed:
        await log_audit(
            conn, ctx, "goal.updated", target=(ENTITY, goal_id), metadata={"fields": changed}
        )
    return dict(row)


async def archive_goal(conn: Connection, ctx: OrgContext, goal_id: UUID) -> None:
    await _goal(conn, ctx, goal_id)
    await conn.execute(
        "update org_goals set deleted_at = now(), deleted_by_user_id = %s,"
        " updated_by_user_id = %s where organization_id = %s and id = %s"
        " and deleted_at is null",
        (ctx.user.id, ctx.user.id, ctx.org.id, goal_id),
    )
    await log_audit(conn, ctx, "goal.archived", target=(ENTITY, goal_id))


async def restore_goal(conn: Connection, ctx: OrgContext, goal_id: UUID) -> dict[str, Any]:
    await _goal(conn, ctx, goal_id, archived=True)
    cur = await conn.execute(
        "update org_goals set deleted_at = null, deleted_by_user_id = null,"
        " updated_by_user_id = %s where organization_id = %s and id = %s"
        " and deleted_at is not null returning *",
        (ctx.user.id, ctx.org.id, goal_id),
    )
    row = await cur.fetchone()
    if row is None:
        raise ApiError(404, "not_found")
    await log_audit(conn, ctx, "goal.restored", target=(ENTITY, goal_id))
    return dict(row)


# --- the widgets ----------------------------------------------------------------------------


class GoalPipeline(BaseModel):
    id: UUID
    name: str


class Segments(BaseModel):
    """Secured value per contribution type, in öre of the goal's currency."""

    money: int
    product: int
    service: int
    discount: int


class SecuredDeal(BaseModel):
    deal_id: UUID
    name: str
    company_name: str | None
    # What the deal adds to the goal (money only when in-kind is left out).
    value_minor: int
    closed_on: date


class LeftOut(BaseModel):
    currency: str
    count: int


class GoalProgress(BaseModel):
    id: UUID
    name: str
    pipeline: GoalPipeline | None
    period_start: date
    period_end: date
    currency: str
    target_minor: int
    include_in_kind: bool
    secured_minor: int
    segments: Segments
    in_pipeline_minor: int
    # Rounded to a whole percent; above 100 when the goal is exceeded.
    percent: int
    remaining_minor: int
    status: Literal["upcoming", "active", "ended"]
    # Days left including today while active; None otherwise.
    days_left: int | None
    latest: list[SecuredDeal]
    other_currency: list[LeftOut]


class GoalsOut(BaseModel):
    today: date
    goals: list[GoalProgress]


# One row per deal of the goal's pipeline(s): its Årsvärde, and its live contributions
# per type (n = 0: the deal has none, so its whole value is Pengar).
_DEALS = sql.SQL("""
    select t.id, t.name, t.currency, t.closed_at, t.expected_close_date, s.category,
           coalesce(t.probability, s.probability, 0) as weight,
           co.name as company_name,
           {ann} as amount,
           c.n, c.money, c.product, c.service, c.discount
      from deals t
      join pipeline_stages s on s.organization_id = t.organization_id and s.id = t.stage_id
      left join companies co on co.organization_id = t.organization_id and co.id = t.company_id
      cross join lateral (
          select count(*) as n,
                 coalesce(sum(x.estimated_value_minor) filter (where x.type = 'money'), 0)
                   as money,
                 coalesce(sum(x.estimated_value_minor) filter (where x.type = 'product'), 0)
                   as product,
                 coalesce(sum(x.estimated_value_minor) filter (where x.type = 'service'), 0)
                   as service,
                 coalesce(sum(x.estimated_value_minor) filter (where x.type = 'discount'), 0)
                   as discount
            from deal_contributions x
           where x.organization_id = t.organization_id and x.deal_id = t.id
             and x.deleted_at is null
      ) c
     where t.organization_id = %(org)s
       and t.deleted_at is null
       and (%(pipeline)s::uuid is null or t.pipeline_id = %(pipeline)s::uuid)
""")

_WON = sql.SQL("category = 'won' and closed_at >= %(from)s and closed_at < %(until)s")
# Open deals that may still close inside the period, while it lasts.
_OPEN = sql.SQL(
    "category = 'open' and %(running)s"
    " and (expected_close_date is null or expected_close_date <= %(end)s)"
)
_MONEY = sql.SQL("(case when n > 0 then money else amount end)")
_IN_KIND = sql.SQL("(case when n > 0 then product + service + discount else 0 end)")
# What one deal adds: money, plus its in-kind value when the goal counts it.
_VALUE = sql.SQL("({money} + case when %(in_kind)s then {in_kind} else 0 end)").format(
    money=_MONEY, in_kind=_IN_KIND
)

_PROGRESS = sql.SQL("""
    with d as ({deals})
    select
      coalesce(sum({money}) filter (where {won} and currency = %(currency)s), 0) as money,
      coalesce(sum(case when n > 0 then product else 0 end)
               filter (where {won} and currency = %(currency)s), 0) as product,
      coalesce(sum(case when n > 0 then service else 0 end)
               filter (where {won} and currency = %(currency)s), 0) as service,
      coalesce(sum(case when n > 0 then discount else 0 end)
               filter (where {won} and currency = %(currency)s), 0) as discount,
      coalesce(round(sum({value} * weight)
               filter (where {open} and currency = %(currency)s) / 100.0), 0) as in_pipeline
      from d
""")

_OTHER = sql.SQL("""
    with d as ({deals})
    select currency, count(*) as n from d where {won} and currency <> %(currency)s
     group by currency order by currency
""")

_LATEST = sql.SQL("""
    with d as ({deals})
    select id, name, company_name, {value} as value, closed_at from d
     where {won} and currency = %(currency)s
     order by closed_at desc, id desc limit %(limit)s
""")


def _percent(secured: int, target: int) -> int:
    """Rounded half up: 412 000 of 600 000 is 69 %."""
    return (secured * 200 + target) // (target * 2)


async def _progress(
    conn: Connection, ctx: OrgContext, goal: Mapping[str, Any], today: date, zone: ZoneInfo
) -> GoalProgress:
    start, end = goal["period_start"], goal["period_end"]
    status: Literal["upcoming", "active", "ended"] = (
        "upcoming" if today < start else "ended" if today > end else "active"
    )
    params = {
        "org": ctx.org.id,
        "pipeline": goal["pipeline_id"],
        "currency": goal["currency"].strip(),
        "in_kind": goal["include_in_kind"],
        "from": datetime.combine(start, time(0), zone),
        "until": datetime.combine(end + timedelta(days=1), time(0), zone),
        "end": end,
        "running": status != "ended",
        "limit": LATEST,
    }
    parts = {
        "deals": _DEALS.format(ann=ANNUALIZED),
        "won": _WON,
        "open": _OPEN,
        "money": _MONEY,
        "value": _VALUE,
    }
    cur = await conn.execute(_PROGRESS.format(**parts), params)
    totals = await cur.fetchone() or {}
    segments = Segments(
        money=int(totals.get("money", 0)),
        product=int(totals.get("product", 0)),
        service=int(totals.get("service", 0)),
        discount=int(totals.get("discount", 0)),
    )
    secured = segments.money + (
        segments.product + segments.service + segments.discount if goal["include_in_kind"] else 0
    )
    cur = await conn.execute(_OTHER.format(**parts), params)
    other = [LeftOut(currency=r["currency"], count=int(r["n"])) for r in await cur.fetchall()]
    cur = await conn.execute(_LATEST.format(**parts), params)
    latest = [
        SecuredDeal(
            deal_id=r["id"],
            name=r["name"],
            company_name=r["company_name"],
            value_minor=int(r["value"]),
            closed_on=to_org_local_date(r["closed_at"], str(zone)),
        )
        for r in await cur.fetchall()
    ]
    pipeline = None
    if goal["pipeline_id"] is not None:
        pipeline = GoalPipeline(id=goal["pipeline_id"], name=goal["pipeline_name"] or "")
    target = int(goal["target_amount_minor"])
    return GoalProgress(
        id=goal["id"],
        name=goal["name"],
        pipeline=pipeline,
        period_start=start,
        period_end=end,
        currency=params["currency"],
        target_minor=target,
        include_in_kind=goal["include_in_kind"],
        secured_minor=secured,
        segments=segments,
        in_pipeline_minor=int(totals.get("in_pipeline", 0)),
        percent=_percent(secured, target),
        remaining_minor=max(target - secured, 0),
        status=status,
        days_left=(end - today).days + 1 if status == "active" else None,
        latest=latest,
        other_currency=other,
    )


async def dashboard_goals(conn: Connection, ctx: OrgContext) -> GoalsOut:
    """One widget per live goal with "Visa på översikten", the current ones first."""
    org_calendar = await engine.org_calendar_at(conn, ctx.org.id, clock.now())
    zone = ZoneInfo(org_calendar.timezone)
    today = to_org_local_date(clock.now(), org_calendar.timezone)
    cur = await conn.execute(
        "select g.*, p.name as pipeline_name from org_goals g"
        " left join pipelines p on p.organization_id = g.organization_id"
        "  and p.id = g.pipeline_id"
        " where g.organization_id = %s and g.deleted_at is null and g.show_on_dashboard"
        " order by g.period_end < %s, g.period_start, g.name, g.id",
        (ctx.org.id, today),
    )
    goals = [dict(row) for row in await cur.fetchall()]
    return GoalsOut(
        today=today, goals=[await _progress(conn, ctx, goal, today, zone) for goal in goals]
    )
