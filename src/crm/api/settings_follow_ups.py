"""Inställningar → Uppföljning (#86): the organization's follow-up rules.

GET /api/o/{org_slug}/settings/follow-ups                          every member
PUT /api/o/{org_slug}/settings/follow-ups                          org.settings.update
GET /api/o/{org_slug}/settings/follow-ups/preview?sent_on=YYYY-MM-DD
    the day an outreach sent on `sent_on` (default today) without a reply first shows up
    in Följ upp idag, with the stored rules and calendar
"""

from datetime import date
from typing import Annotated, Any

from fastapi import Query

from crm.api.calendar import check_supported_date, org_today
from crm.api.settings_calendar import user_ref
from crm.auth.permissions import can
from crm.calendar.org_calendar import get_org_calendar
from crm.follow_ups import settings as service
from crm.follow_ups.settings import RULE_COLUMNS, FollowUpSettings, FollowUpSettingsInput
from crm.tenant.context import OrgContext, OrgContextDep
from crm.tenant.endpoints import NO_RECORD_INPUT, org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import Connection, org_tx

router = org_router(tags=["settings"])

OWN_ORG = "acts only on the caller's own organization's settings; no record ids as input"


def other_org_stop_stage(f: Any) -> dict[str, Any]:
    """Saving another organization's stage as a stop stage: refused, nothing stored."""
    return {
        "path": {},
        "json": {
            "auto_follow_up_enabled": True,
            "first_wait_working_days": 4,
            "next_wait_working_days": 4,
            "max_attempts": 3,
            "reply_scope": "company",
            "auto_create_for": "crm_outreach",
            "default_owner": "sender",
            "stop_stage_ids": [str(f.b.deal.stage_id)],
            "expected_updated_at": None,
        },
        "expect": "no_effect",
    }


async def _settings(conn: Connection, ctx: OrgContext, value: FollowUpSettings) -> dict[str, Any]:
    return {
        "id": str(value.id) if value.id else None,
        **{column: getattr(value.rules, column) for column in RULE_COLUMNS},
        "stop_stage_ids": sorted(str(stage) for stage in value.stop_stage_ids),
        "updated_at": value.updated_at.isoformat() if value.updated_at else None,
        "updated_by": await user_ref(conn, value.updated_by_user_id),
        "can_edit": can(ctx, "org.settings.update"),
    }


@org_endpoint(
    router,
    "GET",
    "/settings/follow-ups",
    permission="records.read",
    kind="read",
    isolation=NO_RECORD_INPUT,
    reason=OWN_ORG,
)
async def get_follow_up_settings(ctx: OrgContextDep) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        return await _settings(conn, ctx, await service.get_follow_up_settings(conn, ctx.org.id))


@org_endpoint(
    router,
    "PUT",
    "/settings/follow-ups",
    permission="org.settings.update",
    kind="write",
    isolation=other_org_stop_stage,
)
async def save_follow_up_settings(
    ctx: OrgContextDep, body: FollowUpSettingsInput
) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        value = await service.update_follow_up_settings(conn, ctx, body)
        return await _settings(conn, ctx, value)


@org_endpoint(
    router,
    "GET",
    "/settings/follow-ups/preview",
    permission="records.read",
    kind="read",
    isolation=NO_RECORD_INPUT,
    reason=OWN_ORG,
)
async def preview(
    ctx: OrgContextDep, sent_on: Annotated[date | None, Query()] = None
) -> dict[str, Any]:
    sent_on = sent_on or org_today(ctx)
    check_supported_date(sent_on, "sent_on")
    async with org_tx(ctx) as conn:
        value = await service.get_follow_up_settings(conn, ctx.org.id)
        org_calendar = await get_org_calendar(conn, ctx.org.id, sent_on)
    wait = value.rules.first_wait_working_days
    return {
        "sent_on": sent_on.isoformat(),
        "due_on": org_calendar.calendar.add_working_days(sent_on, wait).isoformat(),
        "first_wait_working_days": wait,
        "auto_follow_up_enabled": value.rules.auto_follow_up_enabled,
    }
