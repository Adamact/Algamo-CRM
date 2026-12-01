"""Custom field definitions (#47).

GET   /api/o/{org_slug}/custom-fields?object_type=     every member (deactivated ones too)
POST  /api/o/{org_slug}/custom-fields                  org.settings.update
PATCH /api/o/{org_slug}/custom-fields/{field_id}       label, help, required, rule, active
POST  /api/o/{org_slug}/custom-fields/reorder          {"object_type", "ids"}

Definitions are never deleted: deactivating hides a field and keeps its values.
"""

from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import Query, Response
from pydantic import BaseModel, Field

from crm.kunder import custom_fields as service
from crm.kunder.custom_fields import DefinitionInput
from crm.tenant.context import OrgContextDep
from crm.tenant.endpoints import NO_RECORD_INPUT, org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import org_tx

router = org_router(tags=["settings"])

OWN = "the caller's own organization's custom fields; no record ids as input"


def other_org_field(f: Any) -> dict[str, Any]:
    return {"path": {"field_id": f.b.custom_field.id}, "json": {"label": "Kapad"}}


def other_org_reorder(f: Any) -> dict[str, Any]:
    return {
        "path": {},
        "json": {"object_type": "company", "ids": [str(f.b.custom_field.id)]},
        "expect": "no_effect",
    }


class ReorderBody(BaseModel):
    object_type: Literal["company", "person", "deal"]
    ids: list[UUID] = Field(max_length=200)


@org_endpoint(
    router, "GET", "/custom-fields", permission="records.read", kind="list",
    isolation=NO_RECORD_INPUT, reason=OWN,
)  # fmt: skip
async def list_fields(
    ctx: OrgContextDep,
    object_type: Annotated[Literal["company", "person", "deal"] | None, Query()] = None,
) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        rows = await service.definitions(conn, ctx.org.id, object_type)
    return {
        "fields": [service.definition_out(row) for row in rows],
        "max_active": service.MAX_ACTIVE,
    }


@org_endpoint(
    router, "POST", "/custom-fields", permission="org.settings.update", kind="write",
    isolation=NO_RECORD_INPUT, reason=OWN,
)  # fmt: skip
async def create_field(
    ctx: OrgContextDep, body: DefinitionInput, response: Response
) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        field = await service.create_definition(conn, ctx, body)
    response.status_code = 201
    return {"field": field}


@org_endpoint(
    router, "POST", "/custom-fields/reorder", permission="org.settings.update", kind="write",
    isolation=other_org_reorder,
)  # fmt: skip
async def reorder_fields(ctx: OrgContextDep, body: ReorderBody) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        return {"fields": await service.reorder_definitions(conn, ctx, body.object_type, body.ids)}


@org_endpoint(
    router, "PATCH", "/custom-fields/{field_id}", permission="org.settings.update",
    kind="write", isolation=other_org_field,
)  # fmt: skip
async def update_field(ctx: OrgContextDep, field_id: UUID, body: DefinitionInput) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        return {"field": await service.update_definition(conn, ctx, field_id, body)}
