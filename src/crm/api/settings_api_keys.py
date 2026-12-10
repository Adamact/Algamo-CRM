"""Inställningar → API (#135): the organization's API keys, for owners and admins.

    GET   /api/o/{org_slug}/settings/api-keys                    list
    POST  /api/o/{org_slug}/settings/api-keys                    create; the key is in
                                                                 this response only
    PATCH /api/o/{org_slug}/settings/api-keys/{key_id}           rename
    POST  /api/o/{org_slug}/settings/api-keys/{key_id}/revoke    revoke (at once)

All need `api_keys.manage` (403 for everyone else). The key itself is never stored or
returned again; only its prefix is.
"""

from datetime import date, datetime, time, timedelta
from typing import Any, Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import Response
from pydantic import BaseModel, Field

from crm.public_api import key_admin as service
from crm.tenant.context import OrgContext, OrgContextDep
from crm.tenant.endpoints import NO_RECORD_INPUT, org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import org_tx

router = org_router(tags=["api-keys"])


def other_org_api_key(f: Any) -> dict[str, Any]:
    """Isolation fixture (#20): A's admin names organization B's API key."""
    return {"path": {"key_id": f.b.api_key.id}}


def other_org_api_key_rename(f: Any) -> dict[str, Any]:
    return {"path": {"key_id": f.b.api_key.id}, "json": {"name": "Övertagen"}}


class CreateBody(BaseModel):
    name: str = Field(min_length=1, max_length=service.NAME_MAX)
    # "Endast läsa" or "Läsa och skriva" (write is honoured once #136 ships).
    access: Literal["read", "read_write"] = "read"
    # "Giltig till": the key works through this day (the organization's time zone).
    valid_until: date | None = None


class RenameBody(BaseModel):
    name: str = Field(min_length=1, max_length=service.NAME_MAX)


def end_of_day(ctx: OrgContext, day: date) -> datetime:
    """The first moment after `day` in the organization's time zone."""
    return datetime.combine(day + timedelta(days=1), time(), tzinfo=ZoneInfo(ctx.org.time_zone))


async def _listing(ctx: OrgContext) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        keys = await service.list_keys(conn, ctx)
    return {
        "api_keys": keys,
        # "Granska nycklar skapade av personer som har lämnat".
        "review_departed": service.has_keys_from_departed_creators(keys),
    }


@org_endpoint(
    router,
    "GET",
    "/settings/api-keys",
    permission="api_keys.manage",
    kind="list",
    isolation=NO_RECORD_INPUT,
    reason="lists the caller's own organization's API keys",
)
async def list_api_keys(ctx: OrgContextDep) -> dict[str, Any]:
    return await _listing(ctx)


@org_endpoint(
    router,
    "POST",
    "/settings/api-keys",
    permission="api_keys.manage",
    kind="write",
    isolation=NO_RECORD_INPUT,
    reason="creates an API key in the caller's own organization; no record ids as input",
)
async def create_api_key(
    ctx: OrgContextDep, body: CreateBody, response: Response
) -> dict[str, Any]:
    expires_at = end_of_day(ctx, body.valid_until) if body.valid_until else None
    async with org_tx(ctx) as conn:
        key, secret = await service.create_key(
            conn,
            ctx,
            name=body.name,
            scopes=service.SCOPE_SETS[body.access],
            expires_at=expires_at,
        )
    response.status_code = 201
    response.headers["Cache-Control"] = "no-store"
    # The only time the key leaves the server.
    return {"api_key": key, "key": secret}


@org_endpoint(
    router,
    "PATCH",
    "/settings/api-keys/{key_id}",
    permission="api_keys.manage",
    kind="write",
    isolation=other_org_api_key_rename,
)
async def rename_api_key(ctx: OrgContextDep, key_id: UUID, body: RenameBody) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        key = await service.rename_key(conn, ctx, key_id, body.name)
    return {"api_key": key}


@org_endpoint(
    router,
    "POST",
    "/settings/api-keys/{key_id}/revoke",
    permission="api_keys.manage",
    kind="write",
    isolation=other_org_api_key,
)
async def revoke_api_key(ctx: OrgContextDep, key_id: UUID) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        key = await service.revoke_key(conn, ctx, key_id)
    return {"api_key": key}
