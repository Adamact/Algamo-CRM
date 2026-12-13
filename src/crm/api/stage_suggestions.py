"""Förslag från kalendern (#128): moving a deal to "Möte bokat" after a booked meeting.

GET  /api/o/{org_slug}/stage-suggestions?status=open&deal_id=   suggestions (and notices)
POST /api/o/{org_slug}/stage-suggestions/{suggestion_id}/accept  "Flytta"
POST /api/o/{org_slug}/stage-suggestions/{suggestion_id}/dismiss "Ignorera" (or "OK" on a
                                                                  cancelled meeting's notice)

Calendar sync creates them (crm.meetings.meeting_booked). Another organization's
suggestion is 404.
"""

from typing import Any
from uuid import UUID

from fastapi import Query

from crm.meetings import meeting_booked as service
from crm.tenant.context import OrgContextDep
from crm.tenant.endpoints import NO_RECORD_INPUT, org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import org_tx

router = org_router(tags=["stage-suggestions"])


def other_org_suggestion(f: Any) -> dict[str, Any]:
    """Isolation fixture (#20): organization B's suggestion; from A it must give 404."""
    return {"path": {"suggestion_id": str(f.b.stage_suggestion.id)}}


@org_endpoint(
    router,
    "GET",
    "/stage-suggestions",
    permission="records.read",
    kind="read",
    isolation=NO_RECORD_INPUT,
    reason="lists the caller's own organization's suggestions; deal_id only filters them",
)
async def list_suggestions(
    ctx: OrgContextDep,
    status: service.ListStatus = "open",
    deal_id: UUID | None = None,
    limit: int = Query(100, ge=1, le=500),
) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        rows = await service.list_suggestions(
            conn, ctx, status=status, deal_id=deal_id, limit=limit
        )
    return {"suggestions": rows}


@org_endpoint(
    router,
    "POST",
    "/stage-suggestions/{suggestion_id}/accept",
    permission="records.write",
    kind="write",
    isolation=other_org_suggestion,
)
async def accept(ctx: OrgContextDep, suggestion_id: UUID) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        await service.accept(conn, ctx, suggestion_id)
        return await service.suggestion(conn, ctx, suggestion_id)


@org_endpoint(
    router,
    "POST",
    "/stage-suggestions/{suggestion_id}/dismiss",
    permission="records.write",
    kind="write",
    isolation=other_org_suggestion,
)
async def dismiss(ctx: OrgContextDep, suggestion_id: UUID) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        await service.dismiss(conn, ctx, suggestion_id)
        return await service.suggestion(conn, ctx, suggestion_id)
