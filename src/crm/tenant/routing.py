"""`org_router()`: the router every org-scoped API area uses.

    router = org_router(tags=["companies"])

    @router.get("/companies")
    async def list_companies(ctx: OrgContextDep) -> ...:
        async with org_tx(ctx) as conn: ...

Its routes live under `/api/o/{org_slug}/...` and depend on `get_org_context` (which
depends on `require_user`), so an endpoint cannot forget the organization check.
"""

from typing import Any

from fastapi import APIRouter, Depends

from crm.tenant.context import get_org_context

ORG_PREFIX = "/o/{org_slug}"


def org_router(**kwargs: Any) -> APIRouter:
    dependencies = [Depends(get_org_context), *kwargs.pop("dependencies", [])]
    return APIRouter(prefix=ORG_PREFIX, dependencies=dependencies, **kwargs)
