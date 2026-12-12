"""Översikt, the dashboard (#97).

    GET /api/o/{org_slug}/dashboard/kpis?pipeline_id=&owner=&period=&from=&to=
    GET /api/o/{org_slug}/dashboard/pipeline?pipeline_id=&owner=
    GET /api/o/{org_slug}/dashboard/overdue-by-member?owner=
    GET /api/o/{org_slug}/dashboard/funnel?…&unit=&inbound=             (#98)
    GET /api/o/{org_slug}/dashboard/funnel/units?…&unit=&inbound=&step=
    GET /api/o/{org_slug}/dashboard/reply-rate?…&unit=&inbound=
    GET /api/o/{org_slug}/dashboard/lead-sources?…&unit=
    GET /api/o/{org_slug}/dashboard/goals                                (#99)

The shared filter bar (`crm.dashboard.filters`): `pipeline_id` (default: the default
pipeline), `owner` (all | me | a user id) and `period` (this_month, last_month,
this_quarter, this_year, last_12_months, custom with `from` and `to`). Every endpoint
accepts all of them, so the page sends one set; each uses the ones that apply to it.
Every member, Läsare included, may read the dashboard. Aggregates: crm.dashboard.queries;
the funnel (#98): crm.dashboard.funnel and crm.dashboard.reply_rate, with `unit` (company |
contact, "Räkna per") and `inbound` ("Inkludera inkommande leads"). The goals (#99,
crm.dashboard.goals) have their own pipeline and period, so they take no filters.
"""

from datetime import date
from typing import Annotated, Any
from uuid import UUID

from fastapi import Depends, Query

from crm.dashboard import funnel, goals, queries, reply_rate
from crm.dashboard.filters import FilterParams, parse_filters
from crm.tenant.context import OrgContextDep
from crm.tenant.endpoints import NO_RECORD_INPUT, org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import org_tx

router = org_router(tags=["dashboard"])


def filter_params(
    pipeline_id: UUID | None = None,
    owner: Annotated[str, Query(max_length=64)] = "all",
    period: Annotated[str, Query(max_length=32)] = "this_month",
    start: Annotated[date | None, Query(alias="from")] = None,
    end: Annotated[date | None, Query(alias="to")] = None,
) -> FilterParams:
    return FilterParams(pipeline_id=pipeline_id, owner=owner, period=period, start=start, end=end)


FilterParamsDep = Annotated[FilterParams, Depends(filter_params)]


def funnel_options(
    unit: Annotated[str, Query(max_length=16)] = "company", inbound: bool = False
) -> funnel.FunnelOptions:
    return funnel.parse_options(unit, inbound)


FunnelOptionsDep = Annotated[funnel.FunnelOptions, Depends(funnel_options)]


def other_org_pipeline(f: Any) -> dict[str, Any]:
    """Isolation fixture (#20): A asks for organization B's pipeline: not found."""
    return {"path": {}, "params": {"pipeline_id": str(f.b.pipeline.id)}}


def other_org_owner(f: Any) -> dict[str, Any]:
    """Isolation fixture (#20): A filters on one of B's members. The answer is A's (empty
    for that user), never one of B's numbers or names."""
    return {
        "path": {},
        "params": {"owner": str(f.b.follow_up.owner_user_id)},
        "expect": "no_effect",
    }


@org_endpoint(
    router,
    "GET",
    "/dashboard/kpis",
    permission="records.read",
    kind="read",
    isolation=other_org_pipeline,
)
async def dashboard_kpis(ctx: OrgContextDep, params: FilterParamsDep) -> queries.Kpis:
    async with org_tx(ctx) as conn:
        filters = await parse_filters(conn, ctx, params)
        return await queries.kpis(conn, ctx, filters)


@org_endpoint(
    router,
    "GET",
    "/dashboard/pipeline",
    permission="records.read",
    kind="read",
    isolation=other_org_pipeline,
)
async def dashboard_pipeline(
    ctx: OrgContextDep, params: FilterParamsDep
) -> queries.PipelineByStage:
    async with org_tx(ctx) as conn:
        filters = await parse_filters(conn, ctx, params)
        return await queries.pipeline_by_stage(conn, ctx, filters)


@org_endpoint(
    router,
    "GET",
    "/dashboard/overdue-by-member",
    permission="records.read",
    kind="list",
    isolation=other_org_owner,
)
async def dashboard_overdue_by_member(
    ctx: OrgContextDep, params: FilterParamsDep
) -> queries.OverdueByMember:
    async with org_tx(ctx) as conn:
        filters = await parse_filters(conn, ctx, params)
        return await queries.overdue_by_member(conn, ctx, filters)


# --- Tratt (#98) ------------------------------------------------------------------------


@org_endpoint(
    router,
    "GET",
    "/dashboard/funnel",
    permission="records.read",
    kind="read",
    isolation=other_org_pipeline,
)
async def dashboard_funnel(
    ctx: OrgContextDep, params: FilterParamsDep, options: FunnelOptionsDep
) -> funnel.Funnel:
    async with org_tx(ctx) as conn:
        filters = await parse_filters(conn, ctx, params)
        return await funnel.funnel(conn, ctx, await funnel.context(conn, ctx, filters, options))


@org_endpoint(
    router,
    "GET",
    "/dashboard/funnel/units",
    permission="records.read",
    kind="list",
    isolation=other_org_owner,
)
async def dashboard_funnel_units(
    ctx: OrgContextDep,
    params: FilterParamsDep,
    options: FunnelOptionsDep,
    step: Annotated[str, Query(max_length=16)] = "contacted",
) -> funnel.FunnelUnits:
    async with org_tx(ctx) as conn:
        filters = await parse_filters(conn, ctx, params)
        return await funnel.units(conn, await funnel.context(conn, ctx, filters, options), step)


@org_endpoint(
    router,
    "GET",
    "/dashboard/reply-rate",
    permission="records.read",
    kind="read",
    isolation=other_org_pipeline,
)
async def dashboard_reply_rate(
    ctx: OrgContextDep, params: FilterParamsDep, options: FunnelOptionsDep
) -> reply_rate.ReplyRate:
    async with org_tx(ctx) as conn:
        filters = await parse_filters(conn, ctx, params)
        return await reply_rate.reply_rate(conn, await funnel.context(conn, ctx, filters, options))


@org_endpoint(
    router,
    "GET",
    "/dashboard/lead-sources",
    permission="records.read",
    kind="read",
    isolation=other_org_pipeline,
)
async def dashboard_lead_sources(
    ctx: OrgContextDep, params: FilterParamsDep, options: FunnelOptionsDep
) -> funnel.LeadSources:
    async with org_tx(ctx) as conn:
        filters = await parse_filters(conn, ctx, params)
        fc = await funnel.context(conn, ctx, filters, options)
        return await funnel.lead_sources(conn, ctx, fc)


# --- Mål (#99) -------------------------------------------------------------------------


@org_endpoint(
    router,
    "GET",
    "/dashboard/goals",
    permission="records.read",
    kind="list",
    isolation=NO_RECORD_INPUT,
    reason="the caller's own organization's goals; no record ids or filters as input",
)
async def dashboard_goals(ctx: OrgContextDep) -> goals.GoalsOut:
    async with org_tx(ctx) as conn:
        return await goals.dashboard_goals(conn, ctx)
