"""`GET /api/o/{org_slug}/trash`: the Papperskorg (#21)."""

from typing import Annotated, Any
from uuid import UUID

from fastapi import Query

from crm.entities.trash import list_trash
from crm.tenant.context import OrgContextDep
from crm.tenant.endpoints import NO_RECORD_INPUT, org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import org_tx

router = org_router(tags=["trash"])


@org_endpoint(
    router,
    "GET",
    "/trash",
    permission="trash.read_own",
    kind="list",
    isolation=NO_RECORD_INPUT,
    reason="lists the caller's own organization only; filters are not record ids of other orgs",
)
async def trash(
    ctx: OrgContextDep,
    types: Annotated[list[str] | None, Query()] = None,
    q: Annotated[str | None, Query(max_length=200)] = None,
    deleted_by: UUID | None = None,
    cursor: Annotated[str | None, Query(max_length=200)] = None,
) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        return await list_trash(conn, ctx, types=types, q=q, deleted_by=deleted_by, cursor=cursor)
