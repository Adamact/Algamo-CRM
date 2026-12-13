"""Tratt (#98): Kontaktade → Svarat → Möte → Offert → Kund on Översikt, per company or per
contact, and the same steps per lead source ("Per källa"). Definitions: docs/metrics.md.

One CTE query (`_BASE`) gives a row per unit of the cohort: when it entered (`since`),
whether it is an inbound lead, its lead source, its first reply and the furthest funnel
step a linked deal ever reached. The widgets aggregate it in SQL; only the unit list of a
step returns rows, with names, for the drawer.

- Unit, "Räkna per": `company` (default): a company, or a contact without a company at
  the time of the outreach; `contact`: every contact on its own.
- Cohort: units whose first non-voided outreach sent to them (To, not Cc) falls in the
  period; with "Inkludera inkommande leads" also units created in the period with a lead
  source and no outreach before. "Ansvarig" is the sender of the first outreach (the
  record's owner for an inbound lead).
- Svarat: a non-voided reply (auto-replies and bounces are other types) after `since`,
  or any later step. Möte, Offert, Kund: a linked deal (the company's deals; a contact's
  deals as primary contact) ever entered a stage of the pipeline mapped to that step or a
  later one, from the stage transition log, its current stage included. Each step
  counts the units of every later step too.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from psycopg import sql
from pydantic import BaseModel

from crm.core.errors import ApiError
from crm.dashboard.filters import DashboardFilters
from crm.dashboard.queries import PipelineRef, resolve_pipeline
from crm.tenant.context import OrgContext
from crm.tenant.tx import Connection

Unit = Literal["company", "contact"]
UNITS: tuple[str, ...] = ("company", "contact")
Step = Literal["contacted", "replied", "meeting", "offer", "won"]
STEPS: tuple[str, ...] = ("contacted", "replied", "meeting", "offer", "won")
FUNNEL_STEPS: tuple[str, ...] = ("meeting", "offer", "won")
# Below this many units of a base, its rates are hidden ("För lite data").
MIN_UNITS = 5
# The drawer lists at most this many units of a step.
UNIT_LIST_LIMIT = 200
DEFAULT_LAST_STEP_LABEL = "Kund"

# A unit as (type, id): a company, or a contact ("person", like the entity type).
_COMPANY_UNIT = (
    sql.SQL("case when e.company_id is null then 'person' else 'company' end"),
    sql.SQL("coalesce(e.company_id, e.contact_id)"),
)
_CONTACT_UNIT = (sql.SQL("'person'"), sql.SQL("e.contact_id"))

_INBOUND_COMPANIES = sql.SQL("""
    select 'company'::text as unit_type, c.id as unit_id, c.created_at as since,
           true as inbound
      from companies c
     where %(inbound)s and c.organization_id = %(org)s and c.deleted_at is null
       and c.lead_source is not null
       and c.created_at >= %(start)s and c.created_at < %(end)s
       and (%(owner)s::uuid is null or c.owner_user_id = %(owner)s::uuid)
       and not exists (select 1 from first_sent f where f.unit_type = 'company'
                        and f.unit_id = c.id and f.occurred_at <= c.created_at)
       and not exists (select 1 from outreach o where o.unit_type = 'company'
                        and o.unit_id = c.id)
""")
_INBOUND_CONTACTS = sql.SQL("""
    select 'person'::text as unit_type, p.id as unit_id, p.created_at as since,
           true as inbound
      from people p
      join companies c on c.organization_id = p.organization_id and c.id = p.company_id
     where %(inbound)s and p.organization_id = %(org)s and p.deleted_at is null
       and c.lead_source is not null
       and p.created_at >= %(start)s and p.created_at < %(end)s
       and (%(owner)s::uuid is null or p.owner_user_id = %(owner)s::uuid)
       and not exists (select 1 from first_sent f where f.unit_type = 'person'
                        and f.unit_id = p.id and f.occurred_at <= p.created_at)
       and not exists (select 1 from outreach o where o.unit_type = 'person'
                        and o.unit_id = p.id)
""")
_DEALS_OF_COMPANIES = sql.SQL("""
    select 'company'::text as unit_type, d.company_id as unit_id, d.id as deal_id
      from deals d
     where d.organization_id = %(org)s and d.deleted_at is null and d.company_id is not null
    union all
""")

_BASE = sql.SQL("""
with ev as (
    select e.id, e.type, e.occurred_at, e.user_id, e.fulfilled_follow_up_id,
           {unit_type} as unit_type, {unit_id} as unit_id
      from outreach_events e
     where e.organization_id = %(org)s and e.voided_at is null
       and (e.type = 'reply'
            or (e.type = 'sent' and (e.recipient_role is null or e.recipient_role = 'to')))
),
first_sent as (
    select distinct on (unit_type, unit_id) unit_type, unit_id, occurred_at, user_id
      from ev where type = 'sent'
     order by unit_type, unit_id, occurred_at, id
),
outreach as (
    select unit_type, unit_id, occurred_at as since, false as inbound
      from first_sent
     where occurred_at >= %(start)s and occurred_at < %(end)s
       and (%(owner)s::uuid is null or user_id = %(owner)s::uuid)
),
cohort as (
    select * from outreach
    union all
    {inbound}
),
units as (
    select k.unit_type, k.unit_id, k.since, k.inbound,
           case when k.unit_type = 'company' then c.lead_source else pc.lead_source end
               as lead_source,
           case when k.unit_type = 'company' then c.name
                else coalesce(nullif(btrim(concat_ws(' ', p.first_name, p.last_name)), ''),
                              (select pe.email from person_emails pe
                                where pe.organization_id = %(org)s and pe.person_id = p.id
                                  and pe.is_primary and pe.deleted_at is null limit 1))
           end as name
      from cohort k
      left join companies c on k.unit_type = 'company' and c.organization_id = %(org)s
           and c.id = k.unit_id
      left join people p on k.unit_type = 'person' and p.organization_id = %(org)s
           and p.id = k.unit_id
      left join companies pc on pc.organization_id = %(org)s and pc.id = p.company_id
           and pc.deleted_at is null
     where (k.unit_type = 'company' and c.id is not null and c.deleted_at is null)
        or (k.unit_type = 'person' and p.id is not null and p.deleted_at is null)
),
-- Every reply of a unit, so its first one after `since` is found without a join on time.
replies as (
    select unit_type, unit_id, array_agg(occurred_at) as times
      from ev where type = 'reply'
     group by unit_type, unit_id
),
deal_units as (
    {company_deals}
    select 'person'::text as unit_type, d.primary_contact_id as unit_id, d.id as deal_id
      from deals d
     where d.organization_id = %(org)s and d.deleted_at is null
       and d.primary_contact_id is not null
),
-- Every stage a deal ever entered: the transition log and, for deals from before the log
-- (before `crm backfill-stage-transitions` ran), the stage it is in.
deal_stages as (
    select t.deal_id, t.to_stage_id as stage_id from deal_stage_transitions t
     where t.organization_id = %(org)s
    union
    select d.id, d.stage_id from deals d
     where d.organization_id = %(org)s and d.deleted_at is null
),
reached as (
    select du.unit_type, du.unit_id,
           max(case s.funnel_step when 'meeting' then 1 when 'offer' then 2 when 'won' then 3
               end) as rank
      from deal_units du
      join deal_stages x on x.deal_id = du.deal_id
      join pipeline_stages s on s.organization_id = %(org)s and s.id = x.stage_id
           and s.funnel_step is not null
           and (%(pipeline)s::uuid is null or s.pipeline_id = %(pipeline)s::uuid)
     group by du.unit_type, du.unit_id
),
base as (
    select u.unit_type, u.unit_id, u.since, u.inbound, u.lead_source, u.name,
           (select min(x) from unnest(rp.times) x where x > u.since) as first_reply_at,
           coalesce(r.rank, 0) as rank
      from units u
      left join replies rp on rp.unit_type = u.unit_type and rp.unit_id = u.unit_id
      left join reached r on r.unit_type = u.unit_type and r.unit_id = u.unit_id
)
""")

# Per unit: the furthest step, as a number (contacted 0 … won 4).
_STEP_EXPR = sql.SQL(
    "case when rank >= 1 then rank + 1 when first_reply_at is not null then 1 else 0 end"
)


@dataclass(frozen=True)
class FunnelOptions:
    unit: str = "company"
    include_inbound: bool = False


def invalid(field: str) -> ApiError:
    return ApiError(422, "invalid_field", details={"field": field, "reason": "invalid"})


def parse_options(unit: str, inbound: bool) -> FunnelOptions:
    if unit not in UNITS:
        raise invalid("unit")
    return FunnelOptions(unit=unit, include_inbound=inbound)


def rate(part: int, whole: int) -> float | None:
    """A share, or None below MIN_UNITS (hidden: "För lite data")."""
    if whole < MIN_UNITS:
        return None
    return round(part / whole, 4)


def share(part: int, whole: int) -> float | None:
    return round(part / whole, 4) if whole else None


@asynccontextmanager
async def analytic(conn: Connection) -> AsyncIterator[None]:
    """Settings for the funnel's queries, restored afterwards (the transaction's own, so
    they never outlive the request):

    - Hash joins only: the planner cannot estimate how many units a CTE yields, guesses
      one, and a nested loop over 5,000 units and 50,000 events then takes a minute
      instead of milliseconds.
    - 32 MB to sort and hash in: the CTEs hold every outreach event of the organization,
      and with the default 4 MB they spill to temporary files.
    """
    await conn.execute("set local enable_nestloop = off")
    await conn.execute("set local work_mem = '32MB'")
    try:
        yield
    finally:
        await conn.execute("set local enable_nestloop to default")
        await conn.execute("set local work_mem to default")


def base_query(options: FunnelOptions) -> sql.Composed:
    unit_type, unit_id = _COMPANY_UNIT if options.unit == "company" else _CONTACT_UNIT
    inbound = _INBOUND_COMPANIES if options.unit == "company" else _INBOUND_CONTACTS
    return _BASE.format(
        unit_type=unit_type,
        unit_id=unit_id,
        inbound=inbound,
        company_deals=_DEALS_OF_COMPANIES if options.unit == "company" else sql.SQL(""),
    )


@dataclass(frozen=True)
class Context:
    """The resolved filters of one funnel request."""

    pipeline: PipelineRef | None
    params: dict[str, Any]
    options: FunnelOptions
    filters: DashboardFilters


async def context(
    conn: Connection, ctx: OrgContext, filters: DashboardFilters, options: FunnelOptions
) -> Context:
    pipeline = await resolve_pipeline(conn, ctx, filters.pipeline_id)
    start, end = filters.period.bounds(filters.timezone)
    return Context(
        pipeline=pipeline,
        params={
            "org": ctx.org.id,
            "start": start,
            "end": end,
            "owner": filters.owner,
            "pipeline": pipeline.id if pipeline else None,
            "inbound": options.include_inbound,
        },
        options=options,
        filters=filters,
    )


async def last_step_label(conn: Connection, org_id: UUID) -> str:
    cur = await conn.execute(
        "select funnel_last_step_label from org_dashboard_settings where organization_id = %s",
        (org_id,),
    )
    row = await cur.fetchone()
    return str(row["funnel_last_step_label"]) if row else DEFAULT_LAST_STEP_LABEL


# --- Tratt ------------------------------------------------------------------------------


class PeriodRef(BaseModel):
    key: str
    start: str
    end: str


class FunnelStep(BaseModel):
    key: str
    count: int
    # Share of Kontaktade, and of the step before; None when hidden or undefined.
    of_top: float | None
    of_previous: float | None


class Funnel(BaseModel):
    pipeline: PipelineRef | None
    period: PeriodRef
    unit: str
    include_inbound: bool
    last_step_label: str
    min_units: int
    enough_data: bool
    steps: list[FunnelStep]
    # Svarsfrekvens: Svarat / Kontaktade.
    reply_rate: float | None


def _counts_sql(options: FunnelOptions, group: sql.Composable | None = None) -> sql.Composed:
    step = _STEP_EXPR
    columns = sql.SQL(", ").join(
        sql.SQL("count(*) filter (where {step} >= {n}) as {name}").format(
            step=step, n=sql.Literal(n), name=sql.Identifier(name)
        )
        for n, name in enumerate(STEPS)
    )
    query = sql.SQL("{base} select {group}{columns} from base").format(
        base=base_query(options),
        group=sql.SQL("{} as source, ").format(group) if group is not None else sql.SQL(""),
        columns=columns,
    )
    if group is not None:
        query = sql.SQL("{} group by 1").format(query)
    return query


def steps_from(counts: dict[str, Any]) -> list[FunnelStep]:
    top = int(counts["contacted"])
    steps: list[FunnelStep] = []
    previous: int | None = None
    for key in STEPS:
        count = int(counts[key])
        steps.append(
            FunnelStep(
                key=key,
                count=count,
                of_top=rate(count, top),
                # Step to step: shown once the funnel has enough data at the top.
                of_previous=share(count, previous or 0) if top >= MIN_UNITS else None,
            )
        )
        previous = count
    return steps


async def funnel(conn: Connection, ctx: OrgContext, fc: Context) -> Funnel:
    async with analytic(conn):
        cur = await conn.execute(_counts_sql(fc.options), fc.params)
        counts = await cur.fetchone()
    assert counts is not None  # noqa: S101 - an aggregate always returns a row
    contacted = int(counts["contacted"])
    period = fc.filters.period
    return Funnel(
        pipeline=fc.pipeline,
        period=PeriodRef(
            key=period.key, start=period.start.isoformat(), end=period.end.isoformat()
        ),
        unit=fc.options.unit,
        include_inbound=fc.options.include_inbound,
        last_step_label=await last_step_label(conn, ctx.org.id),
        min_units=MIN_UNITS,
        enough_data=contacted >= MIN_UNITS,
        steps=steps_from(counts),
        reply_rate=rate(int(counts["replied"]), contacted),
    )


# --- the drawer: the units of a step ----------------------------------------------------


class FunnelUnit(BaseModel):
    type: Literal["company", "person"]
    id: UUID
    name: str
    inbound: bool
    since: datetime


class FunnelUnits(BaseModel):
    step: str
    total: int
    truncated: bool
    units: list[FunnelUnit]


async def units(conn: Connection, fc: Context, step: str) -> FunnelUnits:
    if step not in STEPS:
        raise invalid("step")
    query = sql.SQL(
        "{base} select unit_type, unit_id, coalesce(name, '') as name, inbound, since,"
        " count(*) over () as total from base where {step} >= {n}"
        ' order by name collate "sv-SE-x-icu", unit_id limit {limit}'
    ).format(
        base=base_query(fc.options),
        step=_STEP_EXPR,
        n=sql.Literal(STEPS.index(step)),
        limit=sql.Literal(UNIT_LIST_LIMIT),
    )
    async with analytic(conn):
        cur = await conn.execute(query, fc.params)
        rows = await cur.fetchall()
    total = int(rows[0]["total"]) if rows else 0
    return FunnelUnits(
        step=step,
        total=total,
        truncated=total > len(rows),
        units=[
            FunnelUnit(
                type=row["unit_type"],
                id=row["unit_id"],
                name=row["name"],
                inbound=row["inbound"],
                since=row["since"],
            )
            for row in rows
        ],
    )


# --- Per källa --------------------------------------------------------------------------


class SourceRow(BaseModel):
    # The option's value; None: "Okänd" (no lead source).
    value: str | None
    label: str | None
    # Seeded and not renamed (#134): the frontend shows `systemValues.<system_key>`.
    system_key: str | None = None
    contacted: int
    replied: int
    meeting: int
    offer: int
    won: int
    reply_rate: float | None


class LeadSources(BaseModel):
    # False when the organization has no lead-source options and no unit has a source.
    available: bool
    last_step_label: str
    min_units: int
    rows: list[SourceRow]
    total: SourceRow


async def lead_sources(conn: Connection, ctx: OrgContext, fc: Context) -> LeadSources:
    """Always with inbound leads: most demos start inbound. The rows add up to the total."""
    options = FunnelOptions(unit=fc.options.unit, include_inbound=True)
    params = {**fc.params, "inbound": True}
    async with analytic(conn):
        cur = await conn.execute(_counts_sql(options, sql.SQL("lead_source")), params)
        by_source = {row["source"]: row for row in await cur.fetchall()}
    cur = await conn.execute(
        "select value, label, system_key, is_active, deleted_at is null as live"
        " from field_options"
        " where organization_id = %s and object_type = 'company' and field_key = 'lead_source'"
        " order by position, label",
        (ctx.org.id,),
    )
    options_rows = await cur.fetchall()
    labels = {row["value"]: row["label"] for row in options_rows}
    system_keys = {row["value"]: row["system_key"] for row in options_rows}
    shown = [row["value"] for row in options_rows if row["is_active"] and row["live"]]
    # Values with units that are no longer offered (or never were) still get their row.
    shown += sorted(value for value in by_source if value is not None and value not in shown)

    def row_for(value: str | None, counts: dict[str, Any] | None) -> SourceRow:
        n = {key: int(counts[key]) if counts else 0 for key in STEPS}
        return SourceRow(
            value=value,
            label=labels.get(value) if value is not None else None,
            system_key=system_keys.get(value) if value is not None else None,
            reply_rate=rate(n["replied"], n["contacted"]),
            **n,
        )

    rows = [row_for(value, by_source.get(value)) for value in shown]
    rows.append(row_for(None, by_source.get(None)))
    totals = {key: sum(int(row[key]) for row in by_source.values()) for key in STEPS}
    return LeadSources(
        available=bool(options_rows) or any(value is not None for value in by_source),
        last_step_label=await last_step_label(conn, ctx.org.id),
        min_units=MIN_UNITS,
        rows=rows,
        total=row_for(None, totals),
    )
