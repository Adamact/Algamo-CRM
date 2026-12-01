"""Kom igång (#29): the checklist and its dismissal.

GET  /api/o/{org_slug}/onboarding           steps the caller may see, with done-state
POST /api/o/{org_slug}/onboarding/dismiss   hide the card for the whole organization
POST /api/o/{org_slug}/onboarding/restore   show it again ("Visa Kom igång igen")
"""

from typing import Any

from crm.tenant import onboarding as service
from crm.tenant.context import OrgContextDep
from crm.tenant.endpoints import NO_RECORD_INPUT, org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import org_tx

router = org_router(tags=["onboarding"])

OWN_ORG = "the caller's own organization only; no record ids as input"


@org_endpoint(
    router,
    "GET",
    "/onboarding",
    permission="records.read",
    kind="read",
    isolation=NO_RECORD_INPUT,
    reason=OWN_ORG,
)
async def checklist(ctx: OrgContextDep) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        return await service.checklist(conn, ctx)


@org_endpoint(
    router,
    "POST",
    "/onboarding/dismiss",
    permission="org.settings.update",
    kind="write",
    isolation=NO_RECORD_INPUT,
    reason=OWN_ORG,
)
async def dismiss(ctx: OrgContextDep) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        await service.set_dismissed(conn, ctx, True)
        return await service.checklist(conn, ctx)


@org_endpoint(
    router,
    "POST",
    "/onboarding/restore",
    permission="org.settings.update",
    kind="write",
    isolation=NO_RECORD_INPUT,
    reason=OWN_ORG,
)
async def restore(ctx: OrgContextDep) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        await service.set_dismissed(conn, ctx, False)
        return await service.checklist(conn, ctx)
