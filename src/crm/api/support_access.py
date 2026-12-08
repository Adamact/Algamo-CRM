"""Support access (#33): an organization's owners grant the platform admin temporary,
audited access (crm.tenant.support_access).

GET  /api/o/{org_slug}/support-access                     (org.settings.update: admins see)
POST /api/o/{org_slug}/support-access                     (support.grant: owners only)
POST /api/o/{org_slug}/support-access/{grant_id}/revoke   (support.grant)
"""

from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import Depends
from pydantic import BaseModel, Field

from crm.auth.deps import get_settings_dep
from crm.auth.permissions import can
from crm.core import clock
from crm.core.config import Settings
from crm.core.errors import ApiError
from crm.tenant import support_access as service
from crm.tenant.context import OrgContextDep
from crm.tenant.endpoints import NO_RECORD_INPUT, org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import org_tx

router = org_router(tags=["support"])

SettingsDep = Annotated[Settings, Depends(get_settings_dep)]


class GrantIn(BaseModel):
    # Optional when exactly one platform admin is configured.
    granted_to_user_id: UUID | None = None
    level: Literal["read_only", "read_write"]
    hours: int = Field(default=service.DEFAULT_HOURS)
    reason: str = Field(min_length=1, max_length=500)


def other_org_grant(f: Any) -> dict[str, Any]:
    """Isolation fixture (#20): A's owner names a grant of organization B."""
    return {"path": {"grant_id": f.b.support_grant.id}}


async def _page(conn: Any, ctx: Any, settings: Settings) -> dict[str, Any]:
    now = clock.now()
    return {
        "grants": [service.present(r, now) for r in await service.list_grants(conn, ctx.org.id)],
        "platform_admins": await service.platform_admins(conn, settings.platform_admin_ids),
        "durations": list(service.DURATION_HOURS),
        "default_hours": service.DEFAULT_HOURS,
        "can_grant": can(ctx, "support.grant"),
    }


@org_endpoint(
    router,
    "GET",
    "/support-access",
    permission="org.settings.update",
    kind="read",
    isolation=NO_RECORD_INPUT,
    reason="lists the caller's own organization's grants only",
)
async def list_support_access(ctx: OrgContextDep, settings: SettingsDep) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        return await _page(conn, ctx, settings)


@org_endpoint(
    router,
    "POST",
    "/support-access",
    permission="support.grant",
    kind="write",
    isolation=NO_RECORD_INPUT,
    reason="creates a grant in the caller's own organization; the platform admin is "
    "checked against PLATFORM_ADMIN_USER_IDS",
    status_code=201,
)
async def grant_support_access(
    ctx: OrgContextDep, settings: SettingsDep, body: GrantIn
) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        grant_id = await service.create_grant(
            conn,
            ctx,
            admin_ids=settings.platform_admin_ids,
            granted_to=body.granted_to_user_id,
            level=body.level,
            hours=body.hours,
            reason=body.reason,
        )
        row = await service.get_grant(conn, ctx.org.id, grant_id)
    if row is None:  # pragma: no cover - just inserted
        raise ApiError(404, "not_found")
    return {"grant": service.present(row, clock.now())}


@org_endpoint(
    router,
    "POST",
    "/support-access/{grant_id}/revoke",
    permission="support.grant",
    kind="write",
    isolation=other_org_grant,
)
async def revoke_support_access(ctx: OrgContextDep, grant_id: UUID) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        await service.revoke_grant(conn, ctx, grant_id)
        row = await service.get_grant(conn, ctx.org.id, grant_id)
    if row is None:  # pragma: no cover - just revoked
        raise ApiError(404, "not_found")
    return {"grant": service.present(row, clock.now())}
