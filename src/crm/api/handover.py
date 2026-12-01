"""Överlämning (#31): preview and execute a handover of a member's records.

GET  /api/o/{org_slug}/handover/preview/{user_id}?include_deleted=   counts and ids per type
POST /api/o/{org_slug}/handover                                       hand the records over

Owners and admins (`handover.any`) hand over anyone's records, members (`handover.own`)
only their own; crm.tenant.handover checks it again.
"""

from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from crm.tenant import handover as service
from crm.tenant.context import OrgContextDep
from crm.tenant.endpoints import org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import org_tx

router = org_router(tags=["handover"])


def preview_isolation(f: Any) -> dict[str, Any]:
    """Organization B's member, asked about from A: 404."""
    return {"path": {"user_id": f.users["b_member"]}}


def handover_isolation(f: Any) -> dict[str, Any]:
    """B's record ids handed over inside A: a no-op, B unchanged."""
    record = f.b.owned_record
    return {
        "path": {},
        "json": {
            "from_user_id": str(f.users["ab_admin"]),
            "to_user_id": str(f.users["a_member"]),
            "records": {record.entity_type: [str(record.id)]},
        },
        "expect": "no_effect",
    }


@org_endpoint(
    router,
    "GET",
    "/handover/preview/{user_id}",
    permission="handover.own",
    kind="read",
    isolation=preview_isolation,
)
async def preview(
    ctx: OrgContextDep, user_id: UUID, include_deleted: bool = False
) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        types = await service.preview(conn, ctx, user_id, include_deleted=include_deleted)
    return {
        "from_user_id": str(user_id),
        "include_deleted": include_deleted,
        "types": [
            {
                "entity_type": t.entity_type,
                "label_key": t.label_key,
                "count": len(t.ids),
                "ids": [str(i) for i in t.ids],
            }
            for t in types
        ],
    }


class HandoverBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    from_user_id: UUID
    to_user_id: UUID
    # Entity type -> the ids from the preview (types the user unchecked are left out).
    records: dict[str, list[UUID]] = Field(max_length=50)
    include_deleted: bool = False
    note: str | None = Field(default=None, max_length=service.NOTE_MAX)


@org_endpoint(
    router,
    "POST",
    "/handover",
    permission="handover.own",
    kind="write",
    isolation=handover_isolation,
)
async def hand_over(ctx: OrgContextDep, body: HandoverBody) -> dict[str, Any]:
    async with org_tx(ctx, source="handover") as conn:
        summary = await service.hand_over(
            conn,
            ctx,
            from_user_id=body.from_user_id,
            to_user_id=body.to_user_id,
            records=body.records,
            include_deleted=body.include_deleted,
            note=body.note,
        )
    return {
        "moved": summary.total,
        "skipped": summary.skipped,
        "counts": summary.counts,
        "to_user_id": str(summary.to_user_id),
    }
