"""Merging companies and contacts, and undoing a merge (#62). The UI is #63.

GET  /api/o/{org_slug}/merge/preview/{entity_type}/{a}/{b}  both records, differing fields,
                                                             default survivor, impact counts
POST /api/o/{org_slug}/merge                                 {entity_type, survivor_id,
                                                             merged_id, field_choices,
                                                             expected_updated_at: {id: ts},
                                                             confirm_different_org_numbers?}
GET  /api/o/{org_slug}/merge/{operation_id}/undo-preview     what comes back, what stays
POST /api/o/{org_slug}/merge/{operation_id}/undo
GET  /api/o/{org_slug}/merge/operations/{entity_type}/{record_id}   records merged into this
                                                             one ("Sammanslagna poster", #63)

Merging needs edit and delete rights. Merge listeners run after the commit.
"""

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from crm.kunder import events
from crm.merge import service, unmerge
from crm.tenant.context import OrgContextDep
from crm.tenant.endpoints import org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import org_tx

router = org_router(tags=["merge"])

EntityType = Literal["company", "person"]


def other_org_preview(f: Any) -> dict[str, Any]:
    return {"path": {"entity_type": "company", "a": f.b.merge.a, "b": f.b.merge.b}}


def other_org_merge(f: Any) -> dict[str, Any]:
    return {
        "path": {},
        "json": {
            "entity_type": "company",
            "survivor_id": str(f.b.merge.a),
            "merged_id": str(f.b.merge.b),
            "field_choices": {},
            "expected_updated_at": {},
        },
    }


def other_org_operation(f: Any) -> dict[str, Any]:
    return {"path": {"operation_id": f.b.merge.operation_id}}


def other_org_record_operations(f: Any) -> dict[str, Any]:
    return {"path": {"entity_type": "company", "record_id": f.b.merge.a}}


class MergeBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    entity_type: EntityType
    survivor_id: UUID
    merged_id: UUID
    field_choices: dict[str, Literal["survivor", "merged"]] = Field(default_factory=dict)
    expected_updated_at: dict[UUID, datetime]
    confirm_different_org_numbers: bool = False


@org_endpoint(
    router, "GET", "/merge/preview/{entity_type}/{a}/{b}", permission="records.write", kind="read",
    isolation=other_org_preview,
)  # fmt: skip
async def merge_preview(
    ctx: OrgContextDep, entity_type: EntityType, a: UUID, b: UUID
) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        return await service.preview(conn, ctx, entity_type, a, b)


@org_endpoint(
    router, "POST", "/merge", permission="records.write", kind="write", isolation=other_org_merge,
)  # fmt: skip
async def merge(ctx: OrgContextDep, body: MergeBody) -> dict[str, Any]:
    async with org_tx(ctx, source="merge") as conn:
        result = await service.merge_records(
            conn,
            ctx,
            body.entity_type,
            body.survivor_id,
            body.merged_id,
            field_choices=body.field_choices,
            expected_updated_at=body.expected_updated_at,
            confirm_different_org_numbers=body.confirm_different_org_numbers,
        )
        if body.entity_type == "person" and result.event.moved_emails:
            await events.emit_contact_emails_changed(
                conn,
                ctx,
                events.ContactEmailsChanged(
                    ctx.org.id, body.survivor_id, added=result.event.moved_emails, reason="merged"
                ),
            )
    await service.notify(result.event)
    return {
        "operation_id": str(result.operation_id),
        "survivor_id": str(body.survivor_id),
        "merged_id": str(body.merged_id),
        "moved": len([m for m in result.moved if not m.get("dropped")]),
    }


@org_endpoint(
    router, "GET", "/merge/{operation_id}/undo-preview", permission="records.write",
    kind="read", isolation=other_org_operation,
)  # fmt: skip
async def undo_preview(ctx: OrgContextDep, operation_id: UUID) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        return unmerge.plan_out(await unmerge.plan_unmerge(conn, ctx, operation_id))


@org_endpoint(
    router, "POST", "/merge/{operation_id}/undo", permission="records.write", kind="write",
    isolation=other_org_operation,
)  # fmt: skip
async def undo(ctx: OrgContextDep, operation_id: UUID) -> dict[str, Any]:
    async with org_tx(ctx, source="merge_undo") as conn:
        result = await unmerge.unmerge(conn, ctx, operation_id)
    await service.notify(result.event)
    return unmerge.plan_out(result.plan)


@org_endpoint(
    router, "GET", "/merge/operations/{entity_type}/{record_id}", permission="records.read",
    kind="read", isolation=other_org_record_operations,
)  # fmt: skip
async def record_operations(
    ctx: OrgContextDep, entity_type: EntityType, record_id: UUID
) -> dict[str, Any]:
    """The merges into this record, newest first, and whether the caller may undo each."""
    async with org_tx(ctx) as conn:
        return {"operations": await unmerge.operations_into(conn, ctx, entity_type, record_id)}
