"""The deals kanban board (#45).

    GET /api/o/{org_slug}/deals/board?pipeline_id=&search=&filters=&show_closed=
    GET /api/o/{org_slug}/deals/board/columns/{stage_id}?cursor=&search=&filters=

Moves use `POST /api/o/{org_slug}/deals/{deal_id}/move` (#37).
"""

from typing import Annotated, Any
from uuid import UUID

from fastapi import Query

from crm.api.record_list import parse_filters
from crm.kunder import deals_board as service
from crm.tenant.context import OrgContextDep
from crm.tenant.endpoints import NO_RECORD_INPUT, org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import org_tx

router = org_router(tags=["deals"])


def other_org_column(f: Any) -> dict[str, Any]:
    """Isolation fixture (#20): A's caller names a stage of organization B."""
    return {"path": {"stage_id": f.b.deal.stage_id}}


@org_endpoint(
    router,
    "GET",
    "/deals/board",
    permission="records.read",
    kind="list",
    isolation=NO_RECORD_INPUT,
    reason="the caller's own organization's deals; a pipeline id of another organization "
    "is not found",
)
async def deals_board(
    ctx: OrgContextDep,
    pipeline_id: UUID | None = None,
    search: Annotated[str | None, Query(max_length=200)] = None,
    filters: Annotated[str | None, Query(max_length=10_000)] = None,
    show_closed: bool = False,
) -> dict[str, Any]:
    parsed = parse_filters(filters)
    async with org_tx(ctx) as conn:
        return await service.board(
            conn,
            ctx,
            pipeline_id=pipeline_id,
            search=search,
            filters=parsed,
            show_closed=show_closed,
        )


@org_endpoint(
    router,
    "GET",
    "/deals/board/columns/{stage_id}",
    permission="records.read",
    kind="list",
    isolation=other_org_column,
)
async def deals_board_column(
    ctx: OrgContextDep,
    stage_id: UUID,
    cursor: Annotated[str | None, Query(max_length=2_000)] = None,
    search: Annotated[str | None, Query(max_length=200)] = None,
    filters: Annotated[str | None, Query(max_length=10_000)] = None,
) -> dict[str, Any]:
    parsed = parse_filters(filters)
    async with org_tx(ctx) as conn:
        return await service.column(
            conn, ctx, stage_id, cursor=cursor, search=search, filters=parsed
        )
