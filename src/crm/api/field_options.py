"""Per-org select options (#35) and their settings (#46).

    GET   /api/o/{org_slug}/field-options?object_type=&field_key=   every member
    GET   /api/o/{org_slug}/field-options/settings?object_type=     with ids and usage counts
    POST  /api/o/{org_slug}/field-options                           {object_type, field_key,
                                                                     label, color?}
    PATCH /api/o/{org_slug}/field-options/{option_id}               {label?, color?,
                                                                     is_default?, is_active?}
    POST  /api/o/{org_slug}/field-options/reorder                   {object_type, field_key,
                                                                     option_ids}

Mutations need `org.settings.update`. Errors: `option_system`, `option_default_inactive`,
`immutable_field`, `stale_write`.
"""

from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import Query, Response
from pydantic import BaseModel, ConfigDict, Field

from crm.kunder import options as service
from crm.kunder import options_admin as admin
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


ObjectType = Literal["company", "person", "deal"]
FIELD_KEY = r"^[a-z][a-z0-9_]*$"


def other_org_option(f: Any) -> dict[str, Any]:
    """Isolation fixture (#20): A's caller names organization B's option."""
    return {"path": {"option_id": f.b.field_option.id}, "json": {"label": "Läckt"}}


def other_org_reorder(f: Any) -> dict[str, Any]:
    option = f.b.field_option
    return {
        "path": {},
        "json": {
            "object_type": option.object_type,
            "field_key": option.field_key,
            "option_ids": [str(option.id)],
        },
    }


class _Body(BaseModel):
    model_config = ConfigDict(extra="ignore")


class NewOption(_Body):
    object_type: ObjectType
    field_key: str = Field(pattern=FIELD_KEY, max_length=63)
    label: str = Field(max_length=500)
    color: str | None = Field(default=None, pattern=r"^[a-z]+$", max_length=20)


class OptionPatch(_Body):
    label: str | None = Field(default=None, max_length=500)
    color: str | None = Field(default=None, pattern=r"^[a-z]+$", max_length=20)
    is_default: bool | None = None
    is_active: bool | None = None
    # Accepted only to be refused with `immutable_field`.
    value: str | None = Field(default=None, max_length=100)
    expected_updated_at: datetime | None = None


class OptionReorder(_Body):
    object_type: ObjectType
    field_key: str = Field(pattern=FIELD_KEY, max_length=63)
    option_ids: list[UUID] = Field(min_length=1, max_length=500)


def _option(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "object_type": row["object_type"],
        "field_key": row["field_key"],
        "value": row["value"],
        "label": row["label"],
        "color": row["color"],
        "position": row["position"],
        "is_default": row["is_default"],
        "is_system": row["is_system"],
        "is_active": row["is_active"],
        "updated_at": row["updated_at"].isoformat(),
    }


@org_endpoint(
    router,
    "GET",
    "/field-options/settings",
    permission="records.read",
    kind="list",
    isolation=NO_RECORD_INPUT,
    reason="lists the caller's own organization's options with usage counts",
)
async def option_settings(
    ctx: OrgContextDep, object_type: Annotated[ObjectType, Query()] = "company"
) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        fields = await admin.settings(conn, ctx, object_type)
    for field in fields:
        for option in field["options"]:
            option["updated_at"] = option["updated_at"].isoformat()
    return {"object_type": object_type, "fields": fields}


@org_endpoint(
    router,
    "POST",
    "/field-options",
    permission="org.settings.update",
    kind="write",
    isolation=NO_RECORD_INPUT,
    reason="adds an option to one of the caller's own organization's fields",
)
async def create_option(ctx: OrgContextDep, body: NewOption, response: Response) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        row = await admin.create_option(
            conn,
            ctx,
            object_type=body.object_type,
            field_key=body.field_key,
            label=body.label,
            color=body.color,
        )
    response.status_code = 201
    return {"option": _option(row)}


@org_endpoint(
    router,
    "POST",
    "/field-options/reorder",
    permission="org.settings.update",
    kind="write",
    isolation=other_org_reorder,
)
async def reorder_options(ctx: OrgContextDep, body: OptionReorder) -> Response:
    async with org_tx(ctx) as conn:
        await admin.reorder_options(
            conn,
            ctx,
            object_type=body.object_type,
            field_key=body.field_key,
            option_ids=body.option_ids,
        )
    return Response(status_code=204)


@org_endpoint(
    router,
    "PATCH",
    "/field-options/{option_id}",
    permission="org.settings.update",
    kind="write",
    isolation=other_org_option,
)
async def update_option(ctx: OrgContextDep, option_id: UUID, body: OptionPatch) -> dict[str, Any]:
    sent = body.model_fields_set
    values = {
        name: getattr(body, name)
        for name in ("label", "color", "is_default", "is_active", "value")
        if name in sent
    }
    async with org_tx(ctx) as conn:
        row = await admin.update_option(conn, ctx, option_id, values, body.expected_updated_at)
    return {"option": _option(row)}
