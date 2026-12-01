"""`GET /api/o/{org_slug}/field-options?object_type=&field_key=`: the organization's select
options (#35), active and inactive, for every member. Editing comes in #46."""

from typing import Annotated, Any, Literal

from fastapi import Query

from crm.kunder import options as service
from crm.tenant.context import OrgContextDep
from crm.tenant.endpoints import NO_RECORD_INPUT, org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import org_tx

router = org_router(tags=["kunder"])


@org_endpoint(
    router,
    "GET",
    "/field-options",
    permission="records.read",
    kind="list",
    isolation=NO_RECORD_INPUT,
    reason="lists the caller's own organization's options; no record ids as input",
)
async def field_options(
    ctx: OrgContextDep,
    object_type: Annotated[Literal["company", "person", "deal"], Query()] = "company",
    field_key: Annotated[str | None, Query(pattern=r"^[a-z][a-z0-9_]*$", max_length=63)] = None,
) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        if field_key is None:
            fields = await service.all_options(conn, ctx.org.id, object_type)
        else:
            fields = {
                field_key: await service.get_options(conn, ctx.org.id, object_type, field_key)
            }
    return {"object_type": object_type, "fields": fields}
