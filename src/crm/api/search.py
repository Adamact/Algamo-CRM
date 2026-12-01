"""Global record search for the ⌘K menu (#51).

GET /api/o/{org_slug}/search?q=              grouped matches, at most 5 per type
GET /api/o/{org_slug}/search/resolve?ids=    Senast besökta: the live records among `ids`
                                             (comma-separated, at most 20)
"""

from typing import Annotated, Any
from uuid import UUID

from fastapi import Query

from crm.core.errors import ApiError
from crm.kunder import search as service
from crm.tenant.context import OrgContextDep
from crm.tenant.endpoints import org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import org_tx

router = org_router(tags=["search"])


def other_org_search(f: Any) -> dict[str, Any]:
    """A's caller searches for the name both organizations share: only A's record."""
    return {"path": {}, "params": {"q": "Ängsbacka"}, "expect": "no_effect"}


def other_org_resolve(f: Any) -> dict[str, Any]:
    """A's caller resolves B's record id: it does not resolve."""
    return {"path": {}, "params": {"ids": str(f.b.company.id)}, "expect": "no_effect"}


@org_endpoint(
    router,
    "GET",
    "/search",
    permission="records.read",
    kind="list",
    isolation=other_org_search,
)
async def search(
    ctx: OrgContextDep, q: Annotated[str, Query(max_length=service.MAX_QUERY)] = ""
) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        return {"groups": await service.search(conn, ctx, q)}


@org_endpoint(
    router,
    "GET",
    "/search/resolve",
    permission="records.read",
    kind="list",
    isolation=other_org_resolve,
)
async def resolve(
    ctx: OrgContextDep, ids: Annotated[str, Query(max_length=1000)] = ""
) -> dict[str, Any]:
    try:
        parsed = [UUID(part) for part in ids.split(",") if part.strip()]
    except ValueError:
        raise ApiError(422, "invalid_ids") from None
    async with org_tx(ctx) as conn:
        return {"records": await service.resolve(conn, ctx, parsed[: service.MAX_RESOLVE])}
