"""In-app notifications (#96): the caller's own, in the organization of the URL.

GET  /api/o/{org_slug}/notifications?cursor=            newest first, 20 per page
GET  /api/o/{org_slug}/notifications/summary            unread count + sidebar badges
POST /api/o/{org_slug}/notifications/{id}/read          mark one read
POST /api/o/{org_slug}/notifications/read-all           mark all read
GET  /api/o/{org_slug}/notifications/preferences        on/off per type
PUT  /api/o/{org_slug}/notifications/preferences        {"preferences": [{type, enabled}]}

Every mutating request is in the audit log (the audit middleware, #19); preference changes
also write field history (old → new per type). In-app only: the CRM sends no email (R1).
"""

from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

import crm.notifications  # noqa: F401 - registers the entities and the producers
from crm.core.errors import ApiError
from crm.notifications import service
from crm.notifications.types import NotificationType
from crm.tenant.context import OrgContextDep
from crm.tenant.endpoints import NO_RECORD_INPUT, org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import org_tx

router = org_router(tags=["notifications"])
OWN = "the caller's own notifications in the caller's own organization; no record ids as input"


def other_org_notification(f: Any) -> dict[str, Any]:
    """Isolation fixture (#20): A's caller marks organization B's notification read."""
    return {"path": {"notification_id": f.b.notification.id}}


class Preference(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: NotificationType
    enabled: bool


class PreferencesBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    preferences: list[Preference] = Field(max_length=20)


@org_endpoint(
    router,
    "GET",
    "/notifications",
    permission="records.read",
    kind="list",
    isolation=NO_RECORD_INPUT,
    reason=OWN,
)
async def list_notifications(ctx: OrgContextDep, cursor: str | None = None) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        try:
            return await service.list_notifications(conn, ctx, cursor)
        except ValueError:
            raise ApiError(400, "invalid_cursor") from None


@org_endpoint(
    router,
    "GET",
    "/notifications/summary",
    permission="records.read",
    kind="read",
    isolation=NO_RECORD_INPUT,
    reason=OWN,
)
async def notification_summary(ctx: OrgContextDep) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        return await service.summary(conn, ctx)


@org_endpoint(
    router,
    "GET",
    "/notifications/preferences",
    permission="records.read",
    kind="read",
    isolation=NO_RECORD_INPUT,
    reason=OWN,
)
async def get_preferences(ctx: OrgContextDep) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        return await service.get_preferences(conn, ctx)


@org_endpoint(
    router,
    "PUT",
    "/notifications/preferences",
    permission="records.read",
    kind="write",
    isolation=NO_RECORD_INPUT,
    reason=OWN,
)
async def put_preferences(ctx: OrgContextDep, body: PreferencesBody) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        return await service.set_preferences(
            conn, ctx, {p.type: p.enabled for p in body.preferences}
        )


@org_endpoint(
    router,
    "POST",
    "/notifications/read-all",
    permission="records.read",
    kind="write",
    isolation=NO_RECORD_INPUT,
    reason=OWN,
)
async def mark_all_read(ctx: OrgContextDep) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        return {"updated": await service.mark_all_read(conn, ctx)}


@org_endpoint(
    router,
    "POST",
    "/notifications/{notification_id}/read",
    permission="records.read",
    kind="write",
    isolation=other_org_notification,
)
async def mark_read(ctx: OrgContextDep, notification_id: UUID) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        out = await service.mark_read(conn, ctx, notification_id)
    if out is None:
        raise ApiError(404, "not_found")
    return out
