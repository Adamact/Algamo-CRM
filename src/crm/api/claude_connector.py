"""The Claude connector's own pages (#391). The MCP endpoint and its OAuth endpoints are in
crm.mcp.app; these are the session-authenticated, CSRF-protected parts.

The consent page (`/connect/claude`), for the signed-in member:

    POST /api/claude-connector/consent           {request}                   what Claude asks
    POST /api/claude-connector/consent/approve   {request, organization_id, allow_write}
                                                                              -> redirect_url
    POST /api/claude-connector/consent/deny      {request}                   -> redirect_url

The request token travels in the body, not the path, so it never lands in an access log.

Inställningar → Claude:

    GET  /api/o/{org_slug}/claude-connector                          switch, address, connections
    PUT  /api/o/{org_slug}/claude-connector                          {enabled?, write_enabled?},
                                                                     admins
    POST /api/o/{org_slug}/claude-connector/grants/{grant_id}/revoke own, or anyone's (admin)
"""

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field

from crm.auth.deps import CurrentUser, get_settings_dep, require_user
from crm.core.config import Settings
from crm.core.db import Database, get_db
from crm.mcp import grants
from crm.tenant.context import OrgContextDep, no_support_session
from crm.tenant.endpoints import NO_RECORD_INPUT, org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import org_tx

consent_router = APIRouter(prefix="/claude-connector/consent", tags=["claude-connector"])
router = org_router(tags=["claude-connector"], dependencies=[Depends(no_support_session)])

UserDep = Annotated[CurrentUser, Depends(require_user)]
DbDep = Annotated[Database, Depends(get_db)]
SettingsDep = Annotated[Settings, Depends(get_settings_dep)]

# A request token: mcpreq_ and 43 characters of base64url.
RequestToken = Annotated[str, Field(min_length=10, max_length=100, pattern=r"^[A-Za-z0-9_-]+$")]


class ConsentBody(BaseModel):
    request: RequestToken


class ApproveBody(BaseModel):
    request: RequestToken
    organization_id: UUID
    # Let Claude create and change records too (`crm.write`); read only when false.
    allow_write: bool = False


class SwitchBody(BaseModel):
    # Either switch, or both; a missing one is left as it is.
    enabled: bool | None = None
    write_enabled: bool | None = None


def _no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


@consent_router.post("")
async def consent(
    body: ConsentBody, user: UserDep, db: DbDep, response: Response
) -> dict[str, Any]:
    _no_store(response)
    return await grants.consent_details(db, user, body.request)


@consent_router.post("/approve")
async def approve(
    body: ApproveBody, user: UserDep, db: DbDep, settings: SettingsDep, response: Response
) -> dict[str, Any]:
    _no_store(response)
    url = await grants.approve(
        db, settings, user, body.request, body.organization_id, allow_write=body.allow_write
    )
    return {"redirect_url": url}


@consent_router.post("/deny")
async def deny(body: ConsentBody, user: UserDep, db: DbDep, response: Response) -> dict[str, Any]:
    _no_store(response)
    return {"redirect_url": await grants.deny(db, body.request)}


def other_org_grant(f: Any) -> dict[str, Any]:
    """Isolation fixture (#20): A's admin names organization B's connection."""
    return {"path": {"grant_id": f.b.mcp_grant.id}}


@org_endpoint(
    router,
    "GET",
    "/claude-connector",
    permission="records.read",
    kind="read",
    isolation=NO_RECORD_INPUT,
    reason="the caller's own organization's switch and connections",
)
async def overview(ctx: OrgContextDep, request: Request) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        return await grants.overview(conn, ctx, request.app.state.settings)


@org_endpoint(
    router,
    "PUT",
    "/claude-connector",
    permission="org.settings.update",
    kind="write",
    isolation=NO_RECORD_INPUT,
    reason="switches the connector, or changes through it, in the caller's own organization",
)
async def switch(ctx: OrgContextDep, body: SwitchBody, request: Request) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        revoked = 0
        if body.enabled is not None:
            revoked = await grants.set_enabled(conn, ctx, body.enabled)
        if body.write_enabled is not None:
            await grants.set_write_enabled(conn, ctx, body.write_enabled)
        result = await grants.overview(conn, ctx, request.app.state.settings)
    return {**result, "revoked": revoked}


@org_endpoint(
    router,
    "POST",
    "/claude-connector/grants/{grant_id}/revoke",
    permission="records.read",
    kind="write",
    isolation=other_org_grant,
)
async def revoke(ctx: OrgContextDep, grant_id: UUID, request: Request) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        await grants.revoke_grant(conn, ctx, grant_id)
        return await grants.overview(conn, ctx, request.app.state.settings)
