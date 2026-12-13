"""Möten (#127): the member's own calendar settings and meetings on records.

PUT  /api/o/{org_slug}/calendar/share        "Dela med organisationen": subject | time_only
POST /api/o/{org_slug}/calendar/disconnect   "Koppla från kalender" ({keep_meetings})
GET  /api/o/{org_slug}/records/{entity_type}/{entity_id}/meetings?upcoming=true
                                             "Kommande möten": the next five meetings

Connecting is "Anslut kalender": GET .../mail/microsoft/connect?calendar=1 (crm.api
.mail_connect). Meetings are also on the record timeline (kind `meeting`). Another
organization's record is 404. Nothing here writes to a calendar (R1).
"""

from typing import Any
from uuid import UUID

from fastapi import Depends
from pydantic import BaseModel, ConfigDict

from crm.core.errors import ApiError
from crm.entities.registry import REGISTRY
from crm.mail import connect_service
from crm.meetings import records as meetings
from crm.meetings import service
from crm.tenant.context import OrgContextDep, no_support_session
from crm.tenant.endpoints import NO_RECORD_INPUT, org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import org_tx
from crm.timeline.service import entity_exists

router = org_router(tags=["meetings"])

OWN = "the caller's own calendar link in the caller's own organization; no record ids as input"


class ShareBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    share: str


class DisconnectBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    keep_meetings: bool = True


@org_endpoint(
    router,
    "PUT",
    "/calendar/share",
    permission="records.read",
    kind="write",
    isolation=NO_RECORD_INPUT,
    reason=OWN,
    dependencies=[Depends(no_support_session)],
)
async def set_share(ctx: OrgContextDep, body: ShareBody) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        await service.set_share(conn, ctx, body.share)
        return await connect_service.card(conn, ctx.user.id, ctx.org.id)


@org_endpoint(
    router,
    "POST",
    "/calendar/disconnect",
    permission="records.read",
    kind="write",
    isolation=NO_RECORD_INPUT,
    reason=OWN,
    dependencies=[Depends(no_support_session)],
)
async def disconnect(ctx: OrgContextDep, body: DisconnectBody) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        removed = await service.disconnect(conn, ctx, keep_meetings=body.keep_meetings)
        card = await connect_service.card(conn, ctx.user.id, ctx.org.id)
    return {**card, "removed": removed}


def record_isolation(f: Any) -> dict[str, Any]:
    """Isolation fixture (#20): organization B's contact; from A it must give 404."""
    return {"path": {"entity_type": "person", "entity_id": str(f.b.person.id)}}


@org_endpoint(
    router,
    "GET",
    "/records/{entity_type}/{entity_id}/meetings",
    permission="records.read",
    kind="read",
    isolation=record_isolation,
)
async def record_meetings(
    ctx: OrgContextDep, entity_type: str, entity_id: UUID, upcoming: bool = True
) -> dict[str, Any]:
    if entity_type not in meetings.RECORD_TYPES:
        raise ApiError(404, "not_found")
    async with org_tx(ctx) as conn:
        entity = REGISTRY.get(entity_type)
        if not await entity_exists(conn, entity, ctx.org.id, entity_id, ctx.user.id):
            raise ApiError(404, "not_found")
        if not upcoming:
            raise ApiError(422, "invalid_field", details={"field": "upcoming", "reason": "only"})
        return {"meetings": await meetings.upcoming(conn, ctx.org.id, entity_type, entity_id)}
