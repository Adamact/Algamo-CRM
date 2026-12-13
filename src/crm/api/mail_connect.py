"""Connecting an Outlook mailbox (#69).

GET  /api/o/{org_slug}/mail/account              the E-post card state (never tokens)
GET  /api/o/{org_slug}/mail/microsoft/connect    302 to Microsoft (`?replace=1` after the
                                                 "Ersätt anslutningen till …?" confirmation,
                                                 `?calendar=1` for "Anslut kalender", #127)
POST /api/o/{org_slug}/mail/links                use an already connected mailbox here too
POST /api/o/{org_slug}/mail/links/{id}/unlink    "Sluta använda i {organisation}" (#70)
PUT  /api/o/{org_slug}/mail/visibility           own share level in this organization (#80)
POST /api/o/{org_slug}/mail/account/disconnect   "Koppla från Outlook" (#70)
GET  /api/mail/microsoft/callback                Microsoft's redirect (fixed URI)

A refusal for lack of admin consent ends on the guide page `…/settings/email/admin-consent`
with `?reason=<code>` (#71, crm.api.mail_admin_consent).

The callback always ends on the organization's E-post page with `?mail=connected` or
`?mail_error=<code>`: codes only, never an address or token in a URL.
"""

import logging
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, ConfigDict

from crm.auth.deps import CurrentUser, get_settings_dep, require_user
from crm.auth.oauth_state import COOKIE_NAME, StateInvalid, clear_flow_cookie, set_flow_cookie
from crm.core.config import Settings
from crm.core.db import Database, get_db
from crm.core.errors import ApiError
from crm.mail import connect_service as service
from crm.mail import disconnect_service, offboarding  # noqa: F401 - registers the hook
from crm.mail.admin_consent import consent_reason
from crm.mail.graph.provider import GraphMailProvider, MailConnectError
from crm.mail.registry import get_mail_provider, register_mail_provider
from crm.mail.repo import links
from crm.security.csrf import require_same_origin_navigation
from crm.tenant.context import OrgContextDep, no_support_session
from crm.tenant.endpoints import NO_RECORD_INPUT, org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import org_tx

logger = logging.getLogger("crm.mail")

register_mail_provider("microsoft", GraphMailProvider)

# A support session (#33) never touches a mailbox.
router = org_router(tags=["mail"], dependencies=[Depends(no_support_session)])
callback_router = APIRouter(prefix="/mail/microsoft", tags=["mail"])

OWN = "the caller's own mailbox in the caller's own organization; no record ids as input"
SettingsDep = Annotated[Settings, Depends(get_settings_dep)]
DbDep = Annotated[Database, Depends(get_db)]


@org_endpoint(
    router,
    "GET",
    "/mail/account",
    permission="records.read",
    kind="read",
    isolation=NO_RECORD_INPUT,
    reason=OWN,
)
async def account(ctx: OrgContextDep) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        return await service.card(conn, ctx.user.id, ctx.org.id)


@org_endpoint(
    router,
    "GET",
    "/mail/microsoft/connect",
    permission="records.read",
    kind="read",
    isolation=NO_RECORD_INPUT,
    reason=OWN,
)
async def connect(
    ctx: OrgContextDep,
    settings: SettingsDep,
    request: Request,
    replace: bool = False,
    calendar: bool = False,
) -> RedirectResponse:
    # A GET, so the CSRF middleware does not see it; but the flow it starts ends by linking
    # (or, with replace, replacing) the caller's mailbox in this organization. Only our own
    # "Anslut Outlook" button may start it, never a link on another site.
    require_same_origin_navigation(request, settings.app_base_url, "mail/microsoft/connect")
    provider = get_mail_provider("microsoft", settings)
    try:
        url, flow = await service.start(
            ctx.db,
            settings,
            provider,
            user_id=ctx.user.id,
            user_email=ctx.user.email,
            org_id=ctx.org.id,
            org_slug=ctx.org.slug,
            replace=replace,
            calendar=calendar,
        )
    except MailConnectError as error:
        return RedirectResponse(
            f"{service.settings_path(ctx.org.slug)}?mail_error={error.code}", status_code=302
        )
    response = RedirectResponse(url, status_code=302)
    set_flow_cookie(response, settings, flow.nonce, path=service.COOKIE_PATH)
    return response


@org_endpoint(
    router,
    "POST",
    "/mail/links",
    permission="records.read",
    kind="write",
    isolation=NO_RECORD_INPUT,
    reason=OWN,
)
async def link_here(ctx: OrgContextDep) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        await service.link_existing(conn, ctx.user.id, ctx.org.id)
        return await service.card(conn, ctx.user.id, ctx.org.id)


class ShareLevelBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    share_level: str


@org_endpoint(
    router,
    "PUT",
    "/mail/visibility",
    permission="records.read",
    kind="write",
    isolation=NO_RECORD_INPUT,
    reason=OWN,
)
async def set_visibility(ctx: OrgContextDep, body: ShareLevelBody) -> dict[str, Any]:
    """ "Vem i {organisation} ser dina e-postmeddelanden?" (#80): the caller's own link."""
    async with org_tx(ctx) as conn:
        await links.set_share_level(conn, ctx.org.id, ctx.user.id, body.share_level)
        return await service.card(conn, ctx.user.id, ctx.org.id)


def other_org_link(f: Any) -> dict[str, Any]:
    """Isolation fixture (#20): A's caller names organization B's mailbox link."""
    return {"path": {"link_id": f.b.mail_link.id}}


@org_endpoint(
    router,
    "POST",
    "/mail/links/{link_id}/unlink",
    permission="records.read",
    kind="write",
    isolation=other_org_link,
)
async def unlink(ctx: OrgContextDep, link_id: UUID) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        await disconnect_service.unlink(conn, ctx.user.id, ctx.org.id, link_id)
        return await service.card(conn, ctx.user.id, ctx.org.id)


@org_endpoint(
    router,
    "POST",
    "/mail/account/disconnect",
    permission="records.read",
    kind="write",
    isolation=NO_RECORD_INPUT,
    reason=OWN,
)
async def disconnect(ctx: OrgContextDep, settings: SettingsDep) -> dict[str, Any]:
    # Graph stops notifying us (#84) before the credentials are shredded.
    await disconnect_service.remove_subscriptions(
        ctx.db, settings, get_mail_provider("microsoft", settings), ctx.user.id
    )
    return await disconnect_service.disconnect(ctx.db, ctx.user.id, ctx.org.id)


def _redirect(outcome: service.Outcome, settings: Settings) -> RedirectResponse:
    if outcome.slug is None:
        target = f"/?mail_error={outcome.code}"
    elif outcome.code == "connected":
        target = f"{service.settings_path(outcome.slug)}?mail=connected"
    elif outcome.code == "calendar_connected":
        target = f"{service.settings_path(outcome.slug)}?calendar=connected"
    elif outcome.code == "calendar_scope_missing":
        # Its own parameter: the mailbox card shows `mail_error` (#127).
        target = f"{service.settings_path(outcome.slug)}?calendar_error=scope_missing"
    else:
        target = f"{service.settings_path(outcome.slug)}?mail_error={outcome.code}"
    response = RedirectResponse(target, status_code=302)
    clear_flow_cookie(response, settings, path=service.COOKIE_PATH)
    return response


@callback_router.get("/callback")
async def callback(
    request: Request,
    user: Annotated[CurrentUser, Depends(require_user)],
    db: DbDep,
    settings: SettingsDep,
    state: str = "",
    code: str = "",
    error: str = "",
    error_description: str = "",
) -> RedirectResponse:
    cookie = request.cookies.get(COOKIE_NAME)
    provider = get_mail_provider("microsoft", settings)
    if error or not code:
        # Still consume the state: it is single use, and it tells where to go back to.
        slug, org_id = await service.abandon(
            db, settings, session_user_id=user.id, state=state, cookie_nonce=cookie
        )
        consent = consent_reason(error, error_description)
        if consent is not None:
            # The tenant needs an IT administrator (#71): the guide page, with the reason
            # as a code only.
            logger.info("mail connect needs admin consent", extra={"reason": consent})
            if slug is None:
                return _redirect(service.Outcome(None, "consent_required"), settings)
            await service.await_consent(db, user_id=user.id, org_id=org_id, reason=consent)
            response = RedirectResponse(
                f"{service.settings_path(slug)}/admin-consent?reason={consent}", status_code=302
            )
            clear_flow_cookie(response, settings, path=service.COOKIE_PATH)
            return response
        reason = "cancelled" if error == "access_denied" else "failed"
        logger.info("mail connect refused by microsoft", extra={"reason": reason})
        return _redirect(service.Outcome(slug, reason), settings)
    try:
        outcome = await service.complete(
            db,
            settings,
            provider,
            session_user_id=user.id,
            state=state,
            cookie_nonce=cookie,
            code=code,
        )
    except StateInvalid as invalid:
        logger.info("mail connect state rejected", extra={"reason": invalid.reason})
        outcome = service.Outcome(None, "state_invalid")
    except ApiError as api_error:
        outcome = service.Outcome(None, api_error.code)
    return _redirect(outcome, settings)
