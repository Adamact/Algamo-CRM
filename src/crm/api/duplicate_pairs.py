"""The Dubbletter page (#63): likely duplicate pairs and "Inte dubbletter".

GET  /api/o/{org_slug}/duplicate-pairs?entity_type=&cursor=&limit=   one page of pairs
GET  /api/o/{org_slug}/duplicate-pairs/counts                        pairs per tab
GET  /api/o/{org_slug}/duplicate-pairs/dismissals?entity_type=       "Visa avfärdade"
POST /api/o/{org_slug}/duplicate-pairs/dismissals                    "Inte dubbletter"
POST /api/o/{org_slug}/duplicate-pairs/dismissals/{id}/revoke        "Ångra"

(`/duplicates/{entity_type}` is #42's check of one record being created, so the pairs
live under their own path.) Reading is for every member; dismissing changes what the
whole organization sees and needs `records.write`. Merging is /merge (#62).
"""

from typing import Annotated, Any
from uuid import UUID

from fastapi import Query
from pydantic import BaseModel, ConfigDict

from crm.dedupe import candidates, dismissals
from crm.dedupe.candidates import EntityType
from crm.tenant.context import OrgContextDep
from crm.tenant.endpoints import NO_RECORD_INPUT, org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import org_tx

router = org_router(tags=["kunder"])

_LIST_REASON = (
    "pairs of the caller's own organization's records; the queries filter on the "
    "organization and the name search reads it from the transaction"
)


def other_org_dismiss(f: Any) -> dict[str, Any]:
    return {
        "path": {},
        "json": {
            "entity_type": "company",
            "record_a_id": str(f.b.duplicate_dismissal.a),
            "record_b_id": str(f.b.duplicate_dismissal.b),
        },
    }


def other_org_revoke(f: Any) -> dict[str, Any]:
    return {"path": {"dismissal_id": f.b.duplicate_dismissal.id}}


@org_endpoint(
    router,
    "GET",
    "/duplicate-pairs",
    permission="records.read",
    kind="list",
    isolation=NO_RECORD_INPUT,
    reason=_LIST_REASON,
)
async def list_pairs(
    ctx: OrgContextDep,
    entity_type: EntityType = "company",
    cursor: Annotated[str | None, Query(max_length=10, pattern=r"^\d+$")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        return await candidates.duplicate_pairs(
            conn, ctx, entity_type, offset=int(cursor or 0), limit=limit
        )


@org_endpoint(
    router,
    "GET",
    "/duplicate-pairs/counts",
    permission="records.read",
    kind="read",
    isolation=NO_RECORD_INPUT,
    reason=_LIST_REASON,
)
async def pair_counts(ctx: OrgContextDep) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        return {"counts": await candidates.counts(conn, ctx)}


@org_endpoint(
    router,
    "GET",
    "/duplicate-pairs/dismissals",
    permission="records.read",
    kind="list",
    isolation=NO_RECORD_INPUT,
    reason="the caller's own organization's dismissals",
)
async def list_dismissals(
    ctx: OrgContextDep, entity_type: EntityType = "company"
) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        return {"dismissals": await dismissals.list_dismissals(conn, ctx, entity_type)}


class DismissBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    entity_type: EntityType
    record_a_id: UUID
    record_b_id: UUID


@org_endpoint(
    router,
    "POST",
    "/duplicate-pairs/dismissals",
    permission="records.write",
    kind="write",
    isolation=other_org_dismiss,
)
async def dismiss_pair(ctx: OrgContextDep, body: DismissBody) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        dismissal = await dismissals.dismiss(
            conn, ctx, body.entity_type, body.record_a_id, body.record_b_id
        )
    return {"dismissal": dismissal}


@org_endpoint(
    router,
    "POST",
    "/duplicate-pairs/dismissals/{dismissal_id}/revoke",
    permission="records.write",
    kind="write",
    isolation=other_org_revoke,
)
async def revoke_dismissal(ctx: OrgContextDep, dismissal_id: UUID) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        return {"dismissal": await dismissals.revoke(conn, ctx, dismissal_id)}
