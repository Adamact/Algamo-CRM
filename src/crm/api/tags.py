"""Tags (#35) and tag management (#46).

GET    /api/o/{org_slug}/tags                      every member; `?usage=true` adds counts
POST   /api/o/{org_slug}/tags                      {"name", "color"?}: the inline "Skapa tagg
                                                   ”{namn}”" in pickers; returns the existing
                                                   tag if the name is taken
PATCH  /api/o/{org_slug}/tags/{tag_id}             {"name"?, "color"?}   (org.settings.update)
DELETE /api/o/{org_slug}/tags/{tag_id}             to the Papperskorg    (org.settings.update)
POST   /api/o/{org_slug}/tags/{tag_id}/merge       {"into_tag_id"}       (org.settings.update)
"""

from typing import Any
from uuid import UUID

from fastapi import Response
from pydantic import BaseModel, Field

from crm.kunder import tags as service
from crm.kunder import tags_admin as admin
from crm.tenant.context import OrgContextDep
from crm.tenant.endpoints import NO_RECORD_INPUT, org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import org_tx

router = org_router(tags=["kunder"])


class TagBody(BaseModel):
    # Unknown fields (an `organization_id`, say) are ignored: the organization is the URL's.
    name: str = Field(max_length=200)
    color: str | None = Field(default=None, pattern=r"^[a-z]+$", max_length=20)


def _tag(row: dict[str, Any]) -> dict[str, Any]:
    return {"id": str(row["id"]), "name": row["name"], "color": row["color"]}


@org_endpoint(
    router,
    "GET",
    "/tags",
    permission="records.read",
    kind="list",
    isolation=NO_RECORD_INPUT,
    reason="lists the caller's own organization's tags; no record ids as input",
)
async def list_tags(ctx: OrgContextDep, usage: bool = False) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        rows = await service.list_tags(conn, ctx)
        if not usage:
            return {"tags": [_tag(row) for row in rows]}
        counts = await admin.usage(conn, ctx)
    return {"tags": [{**_tag(row), "usage": counts.get(str(row["id"]), 0)} for row in rows]}


@org_endpoint(
    router,
    "POST",
    "/tags",
    permission="records.write",
    kind="write",
    isolation=NO_RECORD_INPUT,
    reason="creates a tag in the caller's own organization; no record ids as input",
)
async def create_tag(ctx: OrgContextDep, body: TagBody, response: Response) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        row, created = await service.create_tag(conn, ctx, body.name, body.color)
    response.status_code = 201 if created else 200
    return {"tag": _tag(row), "created": created}


def other_org_tag(f: Any) -> dict[str, Any]:
    """Isolation fixture (#20): A's caller names organization B's tag."""
    return {"path": {"tag_id": f.b.tag.id}, "json": {"name": "Läckt"}}


def other_org_tag_delete(f: Any) -> dict[str, Any]:
    return {"path": {"tag_id": f.b.tag.id}}


def other_org_tag_merge(f: Any) -> dict[str, Any]:
    # B's tag into A's own: still 404, nothing moves.
    return {"path": {"tag_id": f.b.tag.id}, "json": {"into_tag_id": str(f.a.tag.id)}}


class TagPatch(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    color: str | None = Field(default=None, pattern=r"^[a-z]+$", max_length=20)


class MergeBody(BaseModel):
    into_tag_id: UUID


@org_endpoint(
    router,
    "PATCH",
    "/tags/{tag_id}",
    permission="org.settings.update",
    kind="write",
    isolation=other_org_tag,
)
async def update_tag(ctx: OrgContextDep, tag_id: UUID, body: TagPatch) -> dict[str, Any]:
    values = {
        name: getattr(body, name) for name in ("name", "color") if name in body.model_fields_set
    }
    async with org_tx(ctx) as conn:
        row = await admin.update_tag(conn, ctx, tag_id, values)
    return {"tag": _tag(row)}


@org_endpoint(
    router,
    "DELETE",
    "/tags/{tag_id}",
    permission="org.settings.update",
    kind="write",
    isolation=other_org_tag_delete,
)
async def delete_tag(ctx: OrgContextDep, tag_id: UUID) -> Response:
    async with org_tx(ctx) as conn:
        await admin.delete_tag(conn, ctx, tag_id)
    return Response(status_code=204)


@org_endpoint(
    router,
    "POST",
    "/tags/{tag_id}/merge",
    permission="org.settings.update",
    kind="write",
    isolation=other_org_tag_merge,
)
async def merge_tag(ctx: OrgContextDep, tag_id: UUID, body: MergeBody) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        moved = await admin.merge_tag(conn, ctx, tag_id, body.into_tag_id)
    return {"moved": moved}
