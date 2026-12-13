"""The read endpoints of the public API (#135), three per resource:

    GET /api/v1/{resource}                    cursor pages, `updated_since`, `include_deleted`
    GET /api/v1/{resource}/{record_id}
    GET /api/v1/{resource}/{record_id}/history

for companies, people, deals, notes, tasks and quotes (crm.public_api.resources.RESOURCES). A
single record carries its version as `ETag` (for a write's `If-Match`, #136). The writes
are crm.public_api.write; tests/unit/test_public_api_contract.py fails on a route outside
these resources and on a response field that looks like a secret.
"""

import functools
from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response

from crm.public_api import serializers
from crm.public_api.auth import ApiKeyContext, require_api_key
from crm.public_api.etags import etag
from crm.public_api.resources import DEFAULT_LIMIT, MAX_LIMIT, RESOURCES, Resource
from crm.public_api.resources import get_record as get_record_
from crm.public_api.resources import history as history_
from crm.public_api.resources import list_records as list_records_
from crm.tenant.tx import integration_tx

ERRORS: dict[int | str, dict[str, Any]] = {
    401: {
        "model": serializers.ErrorBody,
        "description": "Missing, unknown, revoked or expired key",
    },
    422: {"model": serializers.ErrorBody, "description": "Invalid parameter or cursor"},
    429: {
        "model": serializers.ErrorBody,
        "description": "Rate limited (60 a minute, 5,000 a day per key); see Retry-After",
    },
}
NOT_FOUND: dict[int | str, dict[str, Any]] = {
    404: {"model": serializers.ErrorBody, "description": "No such record in this organization"},
}

Limit = Annotated[int, Query(ge=1, le=MAX_LIMIT, description=f"Page size, at most {MAX_LIMIT}.")]
Cursor = Annotated[
    str | None, Query(max_length=200, description="`next_cursor` of the previous page.")
]
UpdatedSince = Annotated[
    datetime | None,
    Query(description="Only records changed at or after this time (ISO 8601; UTC if no zone)."),
]
IncludeDeleted = Annotated[
    bool, Query(description="Also records in the Papperskorg; they carry `deleted_at`.")
]
Ctx = Annotated[ApiKeyContext, Depends(require_api_key)]


def _camel(name: str) -> str:
    return name[:1].upper() + name[1:]


def _add_resource(router: APIRouter, resource: Resource) -> None:
    model = resource.model
    title = _camel(resource.singular)

    async def list_records(
        ctx: Ctx,
        limit: Limit = DEFAULT_LIMIT,
        cursor: Cursor = None,
        updated_since: UpdatedSince = None,
        include_deleted: IncludeDeleted = False,
    ) -> dict[str, Any]:
        async with integration_tx(ctx.db, ctx.org.id, ctx.request_id) as conn:
            data, next_cursor = await list_records_(
                conn,
                ctx,
                resource,
                limit=limit,
                cursor=cursor,
                updated_since=updated_since,
                include_deleted=include_deleted,
            )
        return {"data": data, "next_cursor": next_cursor}

    async def get_record(
        ctx: Ctx, record_id: UUID, response: Response, include_deleted: IncludeDeleted = False
    ) -> dict[str, Any]:
        async with integration_tx(ctx.db, ctx.org.id, ctx.request_id) as conn:
            data = await get_record_(
                conn, ctx, resource, record_id, include_deleted=include_deleted
            )
        # The version a write's If-Match names (#136).
        response.headers["ETag"] = etag(data.updated_at)  # type: ignore[attr-defined]
        return {"data": data}

    async def get_history(
        ctx: Ctx,
        record_id: UUID,
        limit: Limit = DEFAULT_LIMIT,
        cursor: Cursor = None,
        include_deleted: IncludeDeleted = False,
    ) -> dict[str, Any]:
        async with integration_tx(ctx.db, ctx.org.id, ctx.request_id) as conn:
            data, next_cursor = await history_(
                conn,
                ctx,
                resource,
                record_id,
                limit=limit,
                cursor=cursor,
                include_deleted=include_deleted,
            )
        return {"data": data, "next_cursor": next_cursor}

    tags = [resource.name]
    router.add_api_route(
        f"/{resource.name}",
        list_records,
        methods=["GET"],
        response_model=serializers.Page[model],  # type: ignore[valid-type]
        operation_id=f"list{_camel(resource.name)}",
        summary=f"List {resource.name}",
        tags=tags,
        responses=ERRORS,
    )
    router.add_api_route(
        f"/{resource.name}/{{record_id}}",
        get_record,
        methods=["GET"],
        response_model=serializers.One[model],  # type: ignore[valid-type]
        operation_id=f"get{title}",
        summary=f"Get a {resource.singular}",
        tags=tags,
        responses={**ERRORS, **NOT_FOUND},
    )
    router.add_api_route(
        f"/{resource.name}/{{record_id}}/history",
        get_history,
        methods=["GET"],
        response_model=serializers.Page[serializers.HistoryEntry],
        operation_id=f"get{title}History",
        summary=f"Field history of a {resource.singular}",
        tags=tags,
        responses={**ERRORS, **NOT_FOUND},
    )


# Built once per process and shared by every app (#368); it reads no settings or state.
@functools.cache
def build_router() -> APIRouter:
    router = APIRouter()
    for resource in RESOURCES:
        _add_resource(router, resource)
    return router
