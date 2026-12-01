"""Tags (#35).

GET  /api/o/{org_slug}/tags     every member
POST /api/o/{org_slug}/tags     {"name", "color"?}: the inline "Skapa tagg ”{namn}”" in
                                pickers; returns the existing tag if the name is taken
"""

from typing import Any

from fastapi import Response
from pydantic import BaseModel, Field

from crm.kunder import tags as service
from crm.tenant.context import OrgContextDep
from crm.tenant.endpoints import NO_RECORD_INPUT, org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import org_tx

router = org_router(tags=["kunder"])


class TagBody(BaseModel):
    # Unknown fields (an `organization_id`, say) are ignored: the organization is the URL's.
    name: str = Field(max_length=200)
    color: str | None = Field(default=None, pattern=r"^[a-z]+$", max_length=20)


def _tag(row: dict[str, Any]) -> dict[str, Any]:
    return {"id": str(row["id"]), "name": row["name"], "color": row["color"]}


@org_endpoint(
    router,
    "GET",
    "/tags",
    permission="records.read",
    kind="list",
    isolation=NO_RECORD_INPUT,
    reason="lists the caller's own organization's tags; no record ids as input",
)
async def list_tags(ctx: OrgContextDep) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        rows = await service.list_tags(conn, ctx)
    return {"tags": [_tag(row) for row in rows]}


@org_endpoint(
    router,
    "POST",
    "/tags",
    permission="records.write",
    kind="write",
    isolation=NO_RECORD_INPUT,
    reason="creates a tag in the caller's own organization; no record ids as input",
)
async def create_tag(ctx: OrgContextDep, body: TagBody, response: Response) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        row, created = await service.create_tag(conn, ctx, body.name, body.color)
    response.status_code = 201 if created else 200
    return {"tag": _tag(row), "created": created}
