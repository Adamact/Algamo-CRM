"""Record owners (#30).

POST /api/o/{org_slug}/records/{entity_type}/owner   {"ids": [...], "user_id": ...}
GET  /api/o/{org_slug}/members/assignable            who can be Ansvarig
"""

from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field

from crm.core.text import initials
from crm.entities import ownership as service
from crm.tenant.context import OrgContextDep
from crm.tenant.endpoints import NO_RECORD_INPUT, org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import org_tx

router = org_router(tags=["ownership"])

MAX_IDS = 500


class OwnerBody(BaseModel):
    ids: list[UUID] = Field(min_length=1, max_length=MAX_IDS)
    user_id: UUID | None


def other_org_owned_record(f: Any) -> dict[str, Any]:
    """Isolation fixture (#20): A's caller names B's record; bulk, so a 2xx no-op."""
    return {
        "path": {"entity_type": f.b.owned_record.entity_type},
        "json": {"ids": [str(f.b.owned_record.id)], "user_id": None},
        "expect": "no_effect",
    }


@org_endpoint(
    router,
    "POST",
    "/records/{entity_type}/owner",
    permission="records.write",
    kind="write",
    isolation=other_org_owned_record,
)
async def set_owner(ctx: OrgContextDep, entity_type: str, body: OwnerBody) -> dict[str, int]:
    async with org_tx(ctx) as conn:
        changed = await service.set_owner(conn, ctx, entity_type, body.ids, body.user_id)
    return {"changed": changed}


@org_endpoint(
    router,
    "GET",
    "/members/assignable",
    permission="records.read",
    kind="list",
    isolation=NO_RECORD_INPUT,
    reason="lists the caller's own organization's members; no record ids as input",
)
async def assignable(ctx: OrgContextDep) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        cur = await conn.execute(
            """
            select u.id, u.display_name as name, u.email
            from memberships m join users u on u.id = m.user_id
            where m.organization_id = %s and m.status = 'active'
              and m.role in ('owner', 'admin', 'member')
            order by u.display_name, u.email
            """,
            (ctx.org.id,),
        )
        rows = await cur.fetchall()
    return {
        "members": [
            {
                "id": str(row["id"]),
                "name": row["name"],
                "email": row["email"],
                "initials": initials(row["name"]),
            }
            for row in rows
        ]
    }
