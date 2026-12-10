"""Inställningar → Översikt → Tratt (#98): the funnel's stage mapping and last-step name.

GET /api/o/{org_slug}/settings/dashboard/funnel     every member
PUT /api/o/{org_slug}/settings/dashboard/funnel     org.settings.update (admins)
"""

from typing import Any

from crm.api.settings_calendar import user_ref
from crm.auth.permissions import can
from crm.dashboard import funnel_settings as service
from crm.dashboard.funnel_settings import FunnelSettingsInput
from crm.tenant.context import OrgContext, OrgContextDep
from crm.tenant.endpoints import NO_RECORD_INPUT, org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import Connection, org_tx

router = org_router(tags=["settings"])

OWN_ORG = "reads only the caller's own organization's stages and settings; no record ids"


def other_org_stage(f: Any) -> dict[str, Any]:
    """Mapping another organization's stage: refused, nothing stored."""
    return {
        "path": {},
        "json": {
            "last_step_label": "Kund",
            "stages": [{"stage_id": str(f.b.deal.stage_id), "funnel_step": "won"}],
            "expected_updated_at": None,
        },
        "expect": "no_effect",
    }


async def _response(conn: Connection, ctx: OrgContext, value: dict[str, Any]) -> dict[str, Any]:
    updated_by = value.pop("updated_by_user_id")
    updated_at = value["updated_at"]
    return {
        **value,
        "updated_at": updated_at.isoformat() if updated_at else None,
        "updated_by": await user_ref(conn, updated_by),
        "can_edit": can(ctx, "org.settings.update"),
    }


@org_endpoint(
    router,
    "GET",
    "/settings/dashboard/funnel",
    permission="records.read",
    kind="read",
    isolation=NO_RECORD_INPUT,
    reason=OWN_ORG,
)
async def get_funnel_settings(ctx: OrgContextDep) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        return await _response(conn, ctx, await service.funnel_settings(conn, ctx.org.id))


@org_endpoint(
    router,
    "PUT",
    "/settings/dashboard/funnel",
    permission="org.settings.update",
    kind="write",
    isolation=other_org_stage,
)
async def save_funnel_settings(ctx: OrgContextDep, body: FunnelSettingsInput) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        value = await service.update_funnel_settings(conn, ctx, body)
        return await _response(conn, ctx, value)
