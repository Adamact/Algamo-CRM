"""Saved column mappings for recurring imports (#66).

GET    /api/o/{org_slug}/import-mappings                     `include_deleted`
GET    /api/o/{org_slug}/import-mappings/suggest             `shape`, `headers` (repeated)
POST   /api/o/{org_slug}/import-mappings                     {name, shape, headers, mapping}
GET    /api/o/{org_slug}/import-mappings/{template_id}       with its mapping
PATCH  /api/o/{org_slug}/import-mappings/{template_id}       {name}: rename
DELETE /api/o/{org_slug}/import-mappings/{template_id}       soft delete
POST   /api/o/{org_slug}/import-mappings/{template_id}/restore
GET    /api/o/{org_slug}/import-mappings/{template_id}/history   the timeline entries (#22)

Everything needs the `import` permission (owners, admins, members): a `read_only`
member gets 403. Errors: `mapping_name_taken` (409), `invalid_name`, `invalid_shape`,
`invalid_mapping` (422), `restore_conflict` (409, a live template has the name).
"""

from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import Depends, Query, Response
from pydantic import BaseModel, ConfigDict, Field

from crm.api.timeline import timeline as entity_timeline
from crm.imports import mapping_templates as service
from crm.security.ratelimit import rate_limit
from crm.tenant.context import OrgContextDep
from crm.tenant.endpoints import NO_RECORD_INPUT, org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import org_tx
from crm.timeline.service import DEFAULT_LIMIT, MAX_LIMIT

router = org_router(tags=["import-mappings"])

Shape = Literal["companies", "contacts", "contacts_with_company", "deals_with_company_contact"]
OWN_ORG = "the caller's own organization's mapping templates; no record ids as input"


def other_org_mapping(f: Any) -> dict[str, Any]:
    """Isolation fixture (#20): A's caller names organization B's template."""
    return {"path": {"template_id": f.b.import_mapping.id}}


def other_org_mapping_rename(f: Any) -> dict[str, Any]:
    return {"path": {"template_id": f.b.import_mapping.id}, "json": {"name": "Ändrad"}}


class NewTemplate(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str = Field(max_length=1000)
    shape: Shape
    headers: list[Annotated[str, Field(max_length=500)]] = Field(
        min_length=1, max_length=service.MAX_HEADERS
    )
    mapping: dict[str, Any]


class Rename(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str = Field(max_length=1000)


@org_endpoint(
    router,
    "GET",
    "/import-mappings",
    permission="import",
    kind="list",
    isolation=NO_RECORD_INPUT,
    reason=OWN_ORG,
)
async def list_templates(ctx: OrgContextDep, include_deleted: bool = False) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        templates = await service.list_templates(conn, ctx, include_deleted=include_deleted)
    return {"templates": templates}


@org_endpoint(
    router,
    "GET",
    "/import-mappings/suggest",
    permission="import",
    kind="read",
    isolation=NO_RECORD_INPUT,
    reason=OWN_ORG,
)
async def suggest_template(
    ctx: OrgContextDep,
    shape: Shape = "companies",
    headers: Annotated[
        list[Annotated[str, Field(max_length=500)]] | None, Query(max_length=500)
    ] = None,
) -> dict[str, Any]:
    """ "Den här filen liknar ”Mässlista”": the best template, or `null` (also without
    headers)."""
    if not headers:
        return {"template": None}
    async with org_tx(ctx) as conn:
        return {"template": await service.suggest(conn, ctx, shape, headers)}


@org_endpoint(
    router,
    "POST",
    "/import-mappings",
    permission="import",
    kind="write",
    isolation=NO_RECORD_INPUT,
    reason=OWN_ORG,
    dependencies=[Depends(rate_limit("import"))],
)
async def create_template(
    ctx: OrgContextDep, body: NewTemplate, response: Response
) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        row = await service.create_template(
            conn, ctx, name=body.name, shape=body.shape, headers=body.headers, mapping=body.mapping
        )
    response.status_code = 201
    return {"template": service.template_out(row, with_mapping=True)}


@org_endpoint(
    router,
    "GET",
    "/import-mappings/{template_id}",
    permission="import",
    kind="read",
    isolation=other_org_mapping,
)
async def get_template(ctx: OrgContextDep, template_id: UUID) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        row = await service.live_template(conn, ctx, template_id)
    return {"template": service.template_out(row, with_mapping=True)}


@org_endpoint(
    router,
    "PATCH",
    "/import-mappings/{template_id}",
    permission="import",
    kind="write",
    isolation=other_org_mapping_rename,
)
async def rename_template(ctx: OrgContextDep, template_id: UUID, body: Rename) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        row = await service.rename_template(conn, ctx, template_id, body.name)
    return {"template": service.template_out(row)}


@org_endpoint(
    router,
    "DELETE",
    "/import-mappings/{template_id}",
    permission="import",
    kind="write",
    isolation=other_org_mapping,
)
async def delete_template(ctx: OrgContextDep, template_id: UUID) -> Response:
    async with org_tx(ctx) as conn:
        await service.delete_template(conn, ctx, template_id)
    return Response(status_code=204)


@org_endpoint(
    router,
    "POST",
    "/import-mappings/{template_id}/restore",
    permission="import",
    kind="write",
    isolation=other_org_mapping,
)
async def restore_template(ctx: OrgContextDep, template_id: UUID) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        row = await service.restore_template(conn, ctx, template_id)
    return {"template": service.template_out(row)}


@org_endpoint(
    router,
    "GET",
    "/import-mappings/{template_id}/history",
    permission="import",
    kind="read",
    isolation=other_org_mapping,
)
async def template_history(
    ctx: OrgContextDep,
    template_id: UUID,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
) -> dict[str, Any]:
    """The template's history: created, renamed (old → new), deleted, restored."""
    return await entity_timeline(ctx, service.ENTITY, template_id, cursor, limit)
