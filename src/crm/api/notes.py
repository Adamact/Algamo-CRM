"""Notes (Anteckningar, #40).

GET    /api/o/{org_slug}/notes?company_id=|person_id=|deal_id=
POST   /api/o/{org_slug}/notes                      {title?, body, links: [{entity_type, id}]}
GET    /api/o/{org_slug}/notes/{note_id}
PATCH  /api/o/{org_slug}/notes/{note_id}            {title?, body?, expected_updated_at}
DELETE /api/o/{org_slug}/notes/{note_id}            to the Papperskorg
POST   /api/o/{org_slug}/notes/{note_id}/restore
POST   /api/o/{org_slug}/notes/{note_id}/links      {entity_type, id}
DELETE /api/o/{org_slug}/notes/{note_id}/links/{link_id}
"""

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from fastapi import Response
from pydantic import BaseModel, ConfigDict, Field

from crm.core.errors import ApiError
from crm.kunder import notes as service
from crm.tenant.context import OrgContextDep
from crm.tenant.endpoints import NO_RECORD_INPUT, org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import org_tx

router = org_router(tags=["notes"])

EntityType = Literal["company", "person", "deal"]


def other_org_note(f: Any) -> dict[str, Any]:
    """Isolation fixture (#20): A's caller names organization B's note."""
    return {"path": {"note_id": f.b.note.id}}


def other_org_note_patch(f: Any) -> dict[str, Any]:
    return {
        "path": {"note_id": f.b.note.id},
        "json": {"title": "x", "expected_updated_at": "2026-01-01T00:00:00+00:00"},
    }


def other_org_note_link(f: Any) -> dict[str, Any]:
    return {
        "path": {"note_id": f.b.note.id},
        "json": {"entity_type": "company", "id": str(f.b.note.company_id)},
    }


def other_org_note_link_path(f: Any) -> dict[str, Any]:
    return {"path": {"note_id": f.b.note.id, "link_id": f.b.note.link_id}}


class LinkIn(BaseModel):
    entity_type: EntityType
    id: UUID


class CreateBody(BaseModel):
    # A client `body_text` (or `organization_id`) is ignored: the server extracts the text.
    model_config = ConfigDict(extra="ignore")

    title: str | None = Field(default=None, max_length=300)
    body: dict[str, Any]
    links: list[LinkIn] = Field(min_length=1, max_length=20)


class PatchBody(BaseModel):
    model_config = ConfigDict(extra="ignore")

    title: str | None = Field(default=None, max_length=300)
    body: dict[str, Any] | None = None
    expected_updated_at: datetime


async def _one(ctx: OrgContextDep, note_id: UUID) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        row = await service.live_note(conn, ctx, note_id)
        [note] = await service.present(conn, ctx, [row])
    return note


@org_endpoint(
    router,
    "GET",
    "/notes",
    permission="records.read",
    kind="list",
    isolation=NO_RECORD_INPUT,
    reason="lists notes of a record in the caller's own organization; ids only filter",
)
async def list_notes(
    ctx: OrgContextDep,
    company_id: UUID | None = None,
    person_id: UUID | None = None,
    deal_id: UUID | None = None,
) -> dict[str, Any]:
    targets = [
        (e, i) for e, i in (("company", company_id), ("person", person_id), ("deal", deal_id)) if i
    ]
    if len(targets) > 1:
        raise ApiError(422, "invalid_field", details={"field": "target", "reason": "one"})
    if not targets:
        return {"notes": []}
    entity, target_id = targets[0]
    async with org_tx(ctx) as conn:
        return {"notes": await service.notes_for(conn, ctx, entity, target_id)}


@org_endpoint(
    router,
    "POST",
    "/notes",
    permission="records.write",
    kind="write",
    isolation=NO_RECORD_INPUT,
    reason="creates a note in the caller's own organization; every linked id is checked",
)
async def create_note(ctx: OrgContextDep, body: CreateBody, response: Response) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        row = await service.create_note(
            conn,
            ctx,
            title=body.title,
            body=body.body,
            links=[(link.entity_type, link.id) for link in body.links],
        )
        [note] = await service.present(conn, ctx, [row])
    response.status_code = 201
    return {"note": note}


@org_endpoint(
    router, "GET", "/notes/{note_id}", permission="records.read", kind="read",
    isolation=other_org_note,
)  # fmt: skip
async def get_note(ctx: OrgContextDep, note_id: UUID) -> dict[str, Any]:
    return {"note": await _one(ctx, note_id)}


@org_endpoint(
    router, "PATCH", "/notes/{note_id}", permission="records.write", kind="write",
    isolation=other_org_note_patch,
)  # fmt: skip
async def update_note(ctx: OrgContextDep, note_id: UUID, body: PatchBody) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        row = await service.update_note(
            conn,
            ctx,
            note_id,
            values=body.model_dump(exclude_unset=True, exclude={"expected_updated_at"}),
            expected_updated_at=body.expected_updated_at,
        )
        [note] = await service.present(conn, ctx, [row])
    return {"note": note}


@org_endpoint(
    router, "DELETE", "/notes/{note_id}", permission="records.delete", kind="write",
    isolation=other_org_note,
)  # fmt: skip
async def delete_note(ctx: OrgContextDep, note_id: UUID) -> Response:
    async with org_tx(ctx) as conn:
        await service.delete_note(conn, ctx, note_id)
    return Response(status_code=204)


@org_endpoint(
    router, "POST", "/notes/{note_id}/restore", permission="records.restore_own", kind="write",
    isolation=other_org_note,
)  # fmt: skip
async def restore_note(ctx: OrgContextDep, note_id: UUID) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        await service.restore_note(conn, ctx, note_id)
    return {"note": await _one(ctx, note_id)}


@org_endpoint(
    router, "POST", "/notes/{note_id}/links", permission="records.write", kind="write",
    isolation=other_org_note_link,
)  # fmt: skip
async def add_link(ctx: OrgContextDep, note_id: UUID, body: LinkIn) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        await service.live_note(conn, ctx, note_id)
        await service.set_link(conn, ctx, note_id, body.entity_type, body.id)
    return {"note": await _one(ctx, note_id)}


@org_endpoint(
    router, "DELETE", "/notes/{note_id}/links/{link_id}", permission="records.write",
    kind="write", isolation=other_org_note_link_path,
)  # fmt: skip
async def remove_link(ctx: OrgContextDep, note_id: UUID, link_id: UUID) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        await service.remove_link(conn, ctx, note_id, link_id)
    return {"note": await _one(ctx, note_id)}
