"""Inställningar → Fortnox (#129): Älgamo's own Fortnox, read only, behind a flag.

GET  /api/o/{org_slug}/integrations/fortnox              the connection card (never tokens)
GET  /api/o/{org_slug}/integrations/fortnox/connect      302 to Fortnox ("Anslut Fortnox")
POST /api/o/{org_slug}/integrations/fortnox/disconnect   "Koppla från Fortnox"
GET  /api/integrations/fortnox/callback                  Fortnox's redirect (fixed URI)
PUT  /api/admin/organizations/{org_id}/integrations/fortnox   the flag (platform admin only)

Admins only (`org.settings.update`). While `integrations.fortnox_enabled` is off, every
organization route answers 404, before the permission check, as if it did not exist; a
support session (#33) is refused. The callback always ends on the organization's Fortnox
page with `?fortnox=connected` or `?fortnox_error=<code>`: codes only.
"""

import logging
from typing import Annotated, Any
from uuid import UUID

import httpx
from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, ConfigDict

from crm.api.admin_organizations import PlatformAdmin
from crm.auth.deps import CurrentUser, get_settings_dep, require_user
from crm.auth.oauth_state import COOKIE_NAME, StateInvalid, clear_flow_cookie, set_flow_cookie
from crm.core.config import Settings
from crm.core.db import Database, get_db
from crm.core.errors import ApiError
from crm.integrations import settings as _integration_settings  # noqa: F401 - registers the section
from crm.integrations.fortnox import service
from crm.integrations.fortnox.oauth import FortnoxAuthError, FortnoxOAuth
from crm.security.csrf import require_same_origin_navigation
from crm.tenant.context import OrgContextDep, no_support_session
from crm.tenant.endpoints import NO_RECORD_INPUT, org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import org_tx

logger = logging.getLogger("crm.integrations.fortnox")

SettingsDep = Annotated[Settings, Depends(get_settings_dep)]
DbDep = Annotated[Database, Depends(get_db)]
OWN = "the caller's own organization's Fortnox connection; no record ids as input"


def get_fortnox_transport(request: Request) -> httpx.AsyncBaseTransport | None:
    """The HTTP transport towards Fortnox; tests put an `httpx.MockTransport` on
    `app.state.fortnox_transport`."""
    transport: httpx.AsyncBaseTransport | None = getattr(
        request.app.state, "fortnox_transport", None
    )
    return transport


TransportDep = Annotated[httpx.AsyncBaseTransport | None, Depends(get_fortnox_transport)]


def get_fortnox_oauth(settings: SettingsDep, transport: TransportDep) -> FortnoxOAuth:
    return FortnoxOAuth(settings, transport)


OAuthDep = Annotated[FortnoxOAuth, Depends(get_fortnox_oauth)]


async def require_fortnox_enabled(ctx: OrgContextDep) -> None:
    """404 for every organization without the flag, whoever asks."""
    async with org_tx(ctx, audit=False) as conn:
        enabled = await service.is_enabled(conn, ctx.org.id)
    if not enabled:
        raise ApiError(404, "not_found")


router = org_router(
    tags=["fortnox"],
    dependencies=[Depends(require_fortnox_enabled), Depends(no_support_session)],
)
callback_router = APIRouter(prefix="/integrations/fortnox", tags=["fortnox"])
admin_router = APIRouter(prefix="/admin/organizations", tags=["admin"])


@org_endpoint(
    router,
    "GET",
    "/integrations/fortnox",
    permission="org.settings.update",
    kind="read",
    isolation=NO_RECORD_INPUT,
    reason=OWN,
)
async def fortnox_status(ctx: OrgContextDep, oauth: OAuthDep) -> dict[str, Any]:
    return await service.status(ctx, oauth)


@org_endpoint(
    router,
    "GET",
    "/integrations/fortnox/connect",
    permission="org.settings.update",
    kind="read",
    isolation=NO_RECORD_INPUT,
    reason=OWN,
)
async def fortnox_connect(
    ctx: OrgContextDep, settings: SettingsDep, oauth: OAuthDep, request: Request
) -> RedirectResponse:
    # A GET, so the CSRF middleware does not see it; but the flow it starts ends by storing
    # tokens for this organization. Only our own "Anslut Fortnox" button may start it.
    require_same_origin_navigation(request, settings.app_base_url, "integrations/fortnox/connect")
    try:
        url, flow = await service.start(
            ctx.db,
            settings,
            oauth,
            user_id=ctx.user.id,
            org_id=ctx.org.id,
            org_slug=ctx.org.slug,
        )
    except FortnoxAuthError as error:
        return RedirectResponse(
            f"{service.settings_path(ctx.org.slug)}?fortnox_error={error.code}", status_code=302
        )
    response = RedirectResponse(url, status_code=302)
    set_flow_cookie(response, settings, flow.nonce, path=service.COOKIE_PATH)
    return response


@org_endpoint(
    router,
    "POST",
    "/integrations/fortnox/disconnect",
    permission="org.settings.update",
    kind="write",
    isolation=NO_RECORD_INPUT,
    reason=OWN,
)
async def fortnox_disconnect(
    ctx: OrgContextDep, settings: SettingsDep, oauth: OAuthDep
) -> dict[str, Any]:
    return await service.disconnect(ctx, settings, oauth)


def _redirect(outcome: service.Outcome, settings: Settings) -> RedirectResponse:
    if outcome.slug is None:
        target = f"/?fortnox_error={outcome.code}"
    elif outcome.code == "connected":
        target = f"{service.settings_path(outcome.slug)}?fortnox=connected"
    else:
        target = f"{service.settings_path(outcome.slug)}?fortnox_error={outcome.code}"
    response = RedirectResponse(target, status_code=302)
    clear_flow_cookie(response, settings, path=service.COOKIE_PATH)
    return response


@callback_router.get("/callback")
async def fortnox_callback(
    request: Request,
    user: Annotated[CurrentUser, Depends(require_user)],
    db: DbDep,
    settings: SettingsDep,
    oauth: OAuthDep,
    transport: TransportDep,
    state: str = "",
    code: str = "",
    error: str = "",
) -> RedirectResponse:
    cookie = request.cookies.get(COOKIE_NAME)
    if error or not code:
        # Still consume the state: it is single use, and it tells where to go back to.
        slug = await service.abandon(
            db, settings, session_user_id=user.id, state=state, cookie_nonce=cookie
        )
        reason = "cancelled" if error == "access_denied" else "failed"
        logger.info("fortnox connect refused", extra={"reason": reason})
        return _redirect(service.Outcome(slug, reason), settings)
    try:
        outcome = await service.complete(
            db,
            settings,
            oauth,
            session_user_id=user.id,
            state=state,
            cookie_nonce=cookie,
            code=code,
            transport=transport,
        )
    except StateInvalid as invalid:
        logger.info("fortnox connect state rejected", extra={"reason": invalid.reason})
        outcome = service.Outcome(None, "state_invalid")
    logger.info("fortnox connect finished", extra={"outcome": outcome.code})
    return _redirect(outcome, settings)


class FlagBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool


@admin_router.put("/{org_id}/integrations/fortnox", status_code=204)
async def set_fortnox_flag(
    admin: PlatformAdmin, db: DbDep, org_id: UUID, body: FlagBody
) -> Response:
    await service.set_enabled(db, admin_user_id=admin.id, org_id=org_id, enabled=body.enabled)
    return Response(status_code=204)
