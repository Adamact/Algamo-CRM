"""The Översikt aggregates (#97): KPI tiles, pipeline per stage and overdue follow-ups per
member. Typed results (pydantic) so #98 and #99 can reuse them.

Every number is a SQL aggregate (`GROUP BY`, `FILTER (WHERE ...)`) over the caller's
organization: an explicit `organization_id` filter on top of row-level security, and only
live rows (no soft-deleted deal, stage, follow-up or task). No raw rows reach the client.

Money is the deal's Årsvärde exactly as on the kanban (#45, `deals_board.ANNUALIZED`:
monthly amounts x 12), in öre, summed only in the pipeline's currency. Deals in another
currency are still counted but left out of every sum, and listed per currency
("Ej inräknat: 2 affärer i EUR"); there is no FX conversion.

Overdue follow-ups follow the "Följ upp idag" queue (#90) to the row: open, not deleted,
the contact and the deal not in the Papperskorg, due before the organization's today; a
member's counts equal the queue filtered on that member. Ages are working days of the
organization's calendar (#86).
"""

from datetime import date, timedelta
from typing import Any, Literal
from uuid import UUID

from psycopg import sql
from pydantic import BaseModel

from crm.core import clock
from crm.core.errors import ApiError
from crm.core.text import initials
from crm.dashboard.filters import DashboardFilters
from crm.follow_ups.queue import OWNER_ROLES
from crm.kunder.deals_board import ANNUALIZED, CLOSED_DAYS
from crm.privacy.contactability import CONTACTABLE_SQL
from crm.tenant.context import OrgContext
from crm.tenant.tx import Connection

# --- result models ----------------------------------------------------------------------


class PipelineRef(BaseModel):
    id: UUID
    name: str
    kind: str
    currency: str
    # Shown as `systemValues.<system_key>` while not renamed (#134).
    system_key: str | None = None


class PeriodOut(BaseModel):
    key: str
    start: date
    end: date


class CurrencyCount(BaseModel):
    """Deals left out of a sum because they are in another currency."""

    currency: str
    count: int


class Kpis(BaseModel):
    pipeline: PipelineRef | None
    period: PeriodOut
    # Öppen pipeline / Öppna affärer: current state, the period does not apply.
    open_value_minor: int
    open_count: int
    open_other_currency: list[CurrencyCount]
    # Vunnet i perioden: won deals closed within the period.
    won_value_minor: int
    won_count: int
    won_other_currency: list[CurrencyCount]
    # Att följa upp idag: the Ansvarig's overdue and today follow-ups (the queue's).
    follow_ups_overdue: int
    follow_ups_today: int


class StageBar(BaseModel):
    id: UUID
    key: str
    name: str
    system_key: str | None = None
    category: Literal["open", "won", "lost"]
    probability: int | None
    color: str | None
    count: int
    value_minor: int
    # Årsvärde x the deal's probability (else the stage's), rounded to whole öre.
    weighted_minor: int
    other_currency: list[CurrencyCount]


class PipelineByStage(BaseModel):
    pipeline: PipelineRef | None
    # Won and lost stages count deals closed within this many days, as on the kanban.
    closed_days: int
    stages: list[StageBar]


class MemberOverdue(BaseModel):
    user_id: UUID
    name: str
    initials: str
    # False: deactivated, or no longer allowed to own records ("Inaktiv").
    active: bool
    overdue: int
    # Working days since the oldest overdue follow-up was due; None without overdue ones.
    oldest_working_days: int | None
    today: int
    overdue_tasks: int


class OverdueByMember(BaseModel):
    today: date
    members: list[MemberOverdue]


# --- shared pieces ----------------------------------------------------------------------


async def resolve_pipeline(
    conn: Connection, ctx: OrgContext, pipeline_id: UUID | None
) -> PipelineRef | None:
    """The named pipeline (404 if it is not this organization's live one), else the
    default, else the first; None when the organization has no pipeline."""
    cur = await conn.execute(
        "select id, name, kind, currency, system_key from pipelines"
        " where organization_id = %(org)s"
        " and deleted_at is null and (%(id)s::uuid is null or id = %(id)s::uuid)"
        " order by is_default desc, position, id limit 1",
        {"org": ctx.org.id, "id": pipeline_id},
    )
    row = await cur.fetchone()
    if row is None:
        if pipeline_id is not None:
            raise ApiError(404, "not_found")
        return None
    return PipelineRef(**row)


def _currency_counts(rows: list[dict[str, Any]], column: str) -> list[CurrencyCount]:
    return [
        CurrencyCount(currency=row["currency"], count=int(row[column]))
        for row in rows
        if row[column]
    ]


# The open follow-ups the queue shows, joined as the queue joins them (#90): no
# "Kontakta inte" contacts (#112).
_FOLLOW_UPS = sql.SQL(
    """
      from follow_ups f
      left join people p on p.organization_id = f.organization_id and p.id = f.contact_id
      left join deals d on d.organization_id = f.organization_id and d.id = f.deal_id
     where f.organization_id = %(org)s
       and f.status = 'open'
       and f.deleted_at is null
       and (f.contact_id is null or (__CONTACTABLE__))
       and (f.deal_id is null or d.deleted_at is null)
       and f.due_date <= %(today)s::date
""".replace("__CONTACTABLE__", CONTACTABLE_SQL)
)


# --- KPI tiles --------------------------------------------------------------------------


async def kpis(conn: Connection, ctx: OrgContext, filters: DashboardFilters) -> Kpis:
    pipeline = await resolve_pipeline(conn, ctx, filters.pipeline_id)
    won_from, won_until = filters.period.bounds(filters.timezone)
    totals: dict[str, Any] = {}
    other: list[dict[str, Any]] = []
    if pipeline is not None:
        params = {
            "org": ctx.org.id,
            "pipeline": pipeline.id,
            "currency": pipeline.currency,
            "owner": filters.owner,
            "won_from": won_from,
            "won_until": won_until,
        }
        base = sql.SQL(
            " from deals t join pipeline_stages s on s.organization_id = t.organization_id"
            " and s.id = t.stage_id"
            " where t.organization_id = %(org)s and t.pipeline_id = %(pipeline)s"
            " and t.deleted_at is null"
            " and (%(owner)s::uuid is null or t.owner_user_id = %(owner)s::uuid)"
        )
        is_open = sql.SQL("s.category = 'open'")
        is_won = sql.SQL(
            "s.category = 'won' and t.closed_at >= %(won_from)s and t.closed_at < %(won_until)s"
        )
        cur = await conn.execute(
            sql.SQL(
                "select count(*) filter (where {is_open}) as open_count,"
                " coalesce(sum({ann}) filter (where {is_open} and t.currency = %(currency)s), 0)"
                "   as open_value,"
                " count(*) filter (where {is_won}) as won_count,"
                " coalesce(sum({ann}) filter (where {is_won} and t.currency = %(currency)s), 0)"
                "   as won_value"
                "{base}"
            ).format(is_open=is_open, is_won=is_won, ann=ANNUALIZED, base=base),
            params,
        )
        totals = dict(await cur.fetchone() or {})
        cur = await conn.execute(
            sql.SQL(
                "select t.currency, count(*) filter (where {is_open}) as open_count,"
                " count(*) filter (where {is_won}) as won_count"
                "{base} and t.currency <> %(currency)s group by t.currency order by t.currency"
            ).format(is_open=is_open, is_won=is_won, base=base),
            params,
        )
        other = [dict(row) for row in await cur.fetchall()]

    # Att följa upp idag. With Ansvarig "Alla" the queue lists follow-ups of members who
    # can no longer own records under "Utan aktiv ansvarig", not under Försenade/Idag.
    cur = await conn.execute(
        sql.SQL(
            "select count(*) filter (where f.due_date < %(today)s::date) as overdue,"
            " count(*) filter (where f.due_date = %(today)s::date) as today"
            " {follow_ups}"
            " and (%(owner)s::uuid is not null or exists (select 1 from memberships m"
            "  where m.organization_id = f.organization_id and m.user_id = f.owner_user_id"
            "  and m.status = 'active' and m.role = any(%(owner_roles)s::text[])))"
            " and (%(owner)s::uuid is null or f.owner_user_id = %(owner)s::uuid)"
        ).format(follow_ups=_FOLLOW_UPS),
        {
            "org": ctx.org.id,
            "today": filters.today,
            "owner": filters.owner,
            "owner_roles": OWNER_ROLES,
        },
    )
    follow_ups = await cur.fetchone() or {"overdue": 0, "today": 0}
    period = filters.period
    return Kpis(
        pipeline=pipeline,
        period=PeriodOut(key=period.key, start=period.start, end=period.end),
        open_value_minor=int(totals.get("open_value", 0)),
        open_count=int(totals.get("open_count", 0)),
        open_other_currency=_currency_counts(other, "open_count"),
        won_value_minor=int(totals.get("won_value", 0)),
        won_count=int(totals.get("won_count", 0)),
        won_other_currency=_currency_counts(other, "won_count"),
        follow_ups_overdue=int(follow_ups["overdue"]),
        follow_ups_today=int(follow_ups["today"]),
    )


# --- Pipeline per steg ------------------------------------------------------------------


async def pipeline_by_stage(
    conn: Connection, ctx: OrgContext, filters: DashboardFilters
) -> PipelineByStage:
    """Nuläge: every stage of the pipeline in its configured order with its deals' count,
    value and weighted value. The period does not apply; won and lost stages count deals
    closed in the last CLOSED_DAYS days, like the kanban's columns."""
    pipeline = await resolve_pipeline(conn, ctx, filters.pipeline_id)
    if pipeline is None:
        return PipelineByStage(pipeline=None, closed_days=CLOSED_DAYS, stages=[])
    params = {
        "org": ctx.org.id,
        "pipeline": pipeline.id,
        "currency": pipeline.currency,
        "owner": filters.owner,
        "closed_since": clock.now() - timedelta(days=CLOSED_DAYS),
    }
    deals_in_stage = sql.SQL(
        "t.organization_id = s.organization_id and t.pipeline_id = s.pipeline_id"
        " and t.stage_id = s.id and t.deleted_at is null"
        " and (%(owner)s::uuid is null or t.owner_user_id = %(owner)s::uuid)"
        " and (t.closed_at is null or t.closed_at >= %(closed_since)s)"
    )
    weight = sql.SQL("coalesce(t.probability, s.probability, 0)")
    cur = await conn.execute(
        sql.SQL(
            "select s.id, s.key, s.name, s.category, s.probability, s.color, s.system_key,"
            " count(t.id) as n,"
            " coalesce(sum({ann}) filter (where t.currency = %(currency)s), 0) as value,"
            " coalesce(round(sum({ann} * {weight}) filter (where t.currency = %(currency)s)"
            "   / 100.0), 0) as weighted"
            " from pipeline_stages s left join deals t on {deals_in_stage}"
            " where s.organization_id = %(org)s and s.pipeline_id = %(pipeline)s"
            " and s.deleted_at is null"
            " group by s.id order by s.position, s.id"
        ).format(ann=ANNUALIZED, weight=weight, deals_in_stage=deals_in_stage),
        params,
    )
    stages = [dict(row) for row in await cur.fetchall()]
    cur = await conn.execute(
        sql.SQL(
            "select s.id as stage_id, t.currency, count(*) as n"
            " from pipeline_stages s join deals t on {deals_in_stage}"
            " where s.organization_id = %(org)s and s.pipeline_id = %(pipeline)s"
            " and s.deleted_at is null and t.currency <> %(currency)s"
            " group by s.id, t.currency order by t.currency"
        ).format(deals_in_stage=deals_in_stage),
        params,
    )
    other: dict[UUID, list[CurrencyCount]] = {}
    for row in await cur.fetchall():
        other.setdefault(row["stage_id"], []).append(
            CurrencyCount(currency=row["currency"], count=int(row["n"]))
        )
    return PipelineByStage(
        pipeline=pipeline,
        closed_days=CLOSED_DAYS,
        stages=[
            StageBar(
                id=stage["id"],
                key=stage["key"],
                name=stage["name"],
                system_key=stage["system_key"],
                category=stage["category"],
                probability=stage["probability"],
                color=stage["color"],
                count=int(stage["n"]),
                value_minor=int(stage["value"]),
                weighted_minor=int(stage["weighted"]),
                other_currency=other.get(stage["id"], []),
            )
            for stage in stages
        ],
    )


# --- Försenade uppföljningar per användare ----------------------------------------------

_OVERDUE_BY_MEMBER = sql.SQL("""
with fu as (
    select f.owner_user_id as user_id,
           count(*) filter (where f.due_date < %(today)s::date) as overdue,
           count(*) filter (where f.due_date = %(today)s::date) as today,
           min(f.due_date) filter (where f.due_date < %(today)s::date) as oldest_due
    {follow_ups}
       and (%(owner)s::uuid is null or f.owner_user_id = %(owner)s::uuid)
     group by f.owner_user_id
),
tk as (
    select k.assignee_user_id as user_id, count(*) as overdue_tasks
      from tasks k
     where k.organization_id = %(org)s
       and k.deleted_at is null
       and k.status <> 'done'
       and k.due_date < %(today)s::date
       and k.assignee_user_id is not null
       and (%(owner)s::uuid is null or k.assignee_user_id = %(owner)s::uuid)
     group by k.assignee_user_id
)
select m.user_id,
       coalesce(nullif(btrim(u.display_name), ''), u.email, '') as name,
       (m.status = 'active' and m.role = any(%(owner_roles)s::text[])) as active,
       coalesce(fu.overdue, 0) as overdue,
       fu.oldest_due,
       coalesce(fu.today, 0) as today,
       coalesce(tk.overdue_tasks, 0) as overdue_tasks
  from memberships m
  join users u on u.id = m.user_id
  left join fu on fu.user_id = m.user_id
  left join tk on tk.user_id = m.user_id
 where m.organization_id = %(org)s
   and (fu.user_id is not null or tk.user_id is not null)
 order by coalesce(fu.overdue, 0) desc, fu.oldest_due nulls last,
          coalesce(nullif(btrim(u.display_name), ''), u.email, '') collate "sv-SE-x-icu",
          m.user_id
""").format(follow_ups=_FOLLOW_UPS)


async def overdue_by_member(
    conn: Connection, ctx: OrgContext, filters: DashboardFilters
) -> OverdueByMember:
    """One row per member with overdue or today follow-ups, or overdue tasks; most
    overdue first. Members who left or may no longer own records are `active: false`."""
    cur = await conn.execute(
        _OVERDUE_BY_MEMBER,
        {
            "org": ctx.org.id,
            "today": filters.today,
            "owner": filters.owner,
            "owner_roles": OWNER_ROLES,
        },
    )
    calendar, today = filters.calendar, filters.today
    members = []
    for row in await cur.fetchall():
        oldest: date | None = row["oldest_due"]
        members.append(
            MemberOverdue(
                user_id=row["user_id"],
                name=row["name"],
                initials=initials(row["name"]),
                active=bool(row["active"]),
                overdue=int(row["overdue"]),
                oldest_working_days=(
                    calendar.working_days_between(oldest, today) if oldest else None
                ),
                today=int(row["today"]),
                overdue_tasks=int(row["overdue_tasks"]),
            )
        )
    return OverdueByMember(today=today, members=members)
