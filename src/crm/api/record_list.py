"""`GET /api/o/{org_slug}/records/{entity_type}`: the record table's rows (#38).

Query parameters: `search`, `filters` (JSON list of `{field, op, value}`), `sort`
(`name:asc,created_at:desc`, at most three keys), `cursor`, `limit` (default 50, max 200).
Returns `rows`, `next_cursor` and `total_count`.
"""

import json
from typing import Annotated, Any

from fastapi import Query
from pydantic import TypeAdapter, ValidationError

from crm.records.filters import Filter, FilterError
from crm.records.query import list_records
from crm.tenant.context import OrgContextDep
from crm.tenant.endpoints import NO_RECORD_INPUT, org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import org_tx

router = org_router(tags=["records"])

_FILTERS = TypeAdapter(list[Filter])


def parse_filters(raw: str | None) -> list[Filter]:
    if not raw:
        return []
    try:
        filters = _FILTERS.validate_python(json.loads(raw))
    except (ValueError, ValidationError):
        raise FilterError("json") from None
    if len(filters) > 20:
        raise FilterError("too_many")
    return filters


@org_endpoint(
    router,
    "GET",
    "/records/{entity_type}",
    permission="records.read",
    kind="list",
    isolation=NO_RECORD_INPUT,
    reason="lists the caller's own organization's records; the path names an entity type "
    "and ids in filters only match rows of this organization",
)
async def records(
    ctx: OrgContextDep,
    entity_type: str,
    search: Annotated[str | None, Query(max_length=200)] = None,
    filters: Annotated[str | None, Query(max_length=10_000)] = None,
    sort: Annotated[str | None, Query(max_length=200)] = None,
    cursor: Annotated[str | None, Query(max_length=2_000)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> dict[str, Any]:
    parsed = parse_filters(filters)
    async with org_tx(ctx) as conn:
        page = await list_records(
            conn,
            ctx,
            entity_type,
            search=search,
            filters=parsed,
            sort=sort,
            cursor=cursor,
            limit=limit,
        )
    return {"rows": page.rows, "next_cursor": page.next_cursor, "total_count": page.total_count}
