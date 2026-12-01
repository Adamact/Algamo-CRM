"""Saved views (#43).

    GET    /api/o/{org_slug}/views?object_type=
    POST   /api/o/{org_slug}/views                 {object_type, name, visibility, layout?, config}
    PATCH  /api/o/{org_slug}/views/{view_id}       {name?, visibility?, layout?, config?}
    DELETE /api/o/{org_slug}/views/{view_id}       soft delete (not system views)
    POST   /api/o/{org_slug}/views/{view_id}/duplicate
    GET    /api/o/{org_slug}/views/{view_id}/history

Private views answer 404 to everyone but their owner (crm.kunder.views has the rules).
"""

from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import Query, Response
from pydantic import BaseModel, ConfigDict, Field

from crm.api.timeline import timeline as entity_timeline
from crm.kunder import views as service
from crm.tenant.context import OrgContextDep
from crm.tenant.endpoints import NO_RECORD_INPUT, org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import org_tx
from crm.timeline.service import DEFAULT_LIMIT, MAX_LIMIT

router = org_router(tags=["views"])

ObjectType = Literal["company", "person", "deal"]
Visibility = Literal["organization", "private"]
Layout = Literal["table", "kanban"]


def other_org_view(f: Any) -> dict[str, Any]:
    """Isolation fixture (#20): A's caller names organization B's view."""
    return {"path": {"view_id": f.b.saved_view.id}}


def other_org_view_patch(f: Any) -> dict[str, Any]:
    return {"path": {"view_id": f.b.saved_view.id}, "json": {"layout": "table"}}


class CreateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    object_type: ObjectType
    name: str = Field(max_length=200)
    visibility: Visibility
    layout: Layout = "table"
    config: dict[str, Any]


class PatchBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, max_length=200)
    visibility: Visibility | None = None
    layout: Layout | None = None
    config: dict[str, Any] | None = None


@org_endpoint(
    router,
    "GET",
    "/views",
    permission="records.read",
    kind="list",
    isolation=NO_RECORD_INPUT,
    reason="lists the caller's own organization's views (shared, and the caller's private)",
)
async def list_views(ctx: OrgContextDep, object_type: ObjectType | None = None) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        rows = await service.list_views(conn, ctx, object_type)
    return {"views": [service.present(ctx, row) for row in rows]}


@org_endpoint(
    router,
    "POST",
    "/views",
    permission="records.read",
    kind="write",
    isolation=NO_RECORD_INPUT,
    reason="creates a view in the caller's own organization; ids in its filters only match "
    "rows of this organization",
)
async def create_view(ctx: OrgContextDep, body: CreateBody, response: Response) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        row = await service.create_view(
            conn,
            ctx,
            object_type=body.object_type,
            name=body.name,
            visibility=body.visibility,
            layout=body.layout,
            config=body.config,
        )
    response.status_code = 201
    return {"view": service.present(ctx, row)}


@org_endpoint(
    router, "PATCH", "/views/{view_id}", permission="records.read", kind="write",
    isolation=other_org_view_patch,
)  # fmt: skip
async def update_view(ctx: OrgContextDep, view_id: UUID, body: PatchBody) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        row = await service.update_view(conn, ctx, view_id, body.model_dump(exclude_unset=True))
    return {"view": service.present(ctx, row)}


@org_endpoint(
    router, "DELETE", "/views/{view_id}", permission="records.read", kind="write",
    isolation=other_org_view,
)  # fmt: skip
async def delete_view(ctx: OrgContextDep, view_id: UUID) -> Response:
    async with org_tx(ctx) as conn:
        await service.delete_view(conn, ctx, view_id)
    return Response(status_code=204)


@org_endpoint(
    router, "POST", "/views/{view_id}/duplicate", permission="records.read", kind="write",
    isolation=other_org_view,
)  # fmt: skip
async def duplicate_view(ctx: OrgContextDep, view_id: UUID, response: Response) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        row = await service.duplicate_view(conn, ctx, view_id)
    response.status_code = 201
    return {"view": service.present(ctx, row)}


@org_endpoint(
    router, "GET", "/views/{view_id}/history", permission="records.read", kind="read",
    isolation=other_org_view,
)  # fmt: skip
async def view_history(
    ctx: OrgContextDep,
    view_id: UUID,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
) -> dict[str, Any]:
    """Config, name and visibility changes as the timeline (#22) shows them; a private
    view's history answers 404 to everyone but its owner."""
    return await entity_timeline(ctx, "saved_view", view_id, cursor, limit)
