"""A Gmail mailbox for metadata sync (#125): "Anslut Gmail" on Inställningar → E-post.

GET  /api/o/{org_slug}/mail/google              the Gmail card (never a token)
GET  /api/o/{org_slug}/mail/google/connect      302 to Google: scope `gmail.metadata` only
POST /api/o/{org_slug}/mail/google/link         use the Gmail mailbox in this organization too
POST /api/o/{org_slug}/mail/google/disconnect   "Koppla från Gmail": the grant revoked, the
                                                tokens deleted, every link removed
POST /api/o/{org_slug}/mail/google/sync         "Synka nu": at most once a minute (429)
GET  /api/mail/google/callback                  Google's redirect (fixed URI)

Only the caller's own mailbox, in the caller's own organization: no record ids as input.
The callback always ends on the organization's E-post page with `?gmail=connected` or
`?gmail_error=<code>` (`gmail_forbidden_scope`: "Kontot har behörigheter som Älgamo CRM
inte får använda"; `gmail_scope_missing`, `gmail_other_account`,
`mailbox_connected_elsewhere`, `gmail_not_available`, `cancelled`, `failed`): codes
only, never an address or a token in a URL. The CRM can never send through Gmail (R1).
"""

import logging
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse

from crm.auth.deps import CurrentUser, get_settings_dep, require_user
from crm.auth.oauth_state import COOKIE_NAME, StateInvalid, clear_flow_cookie, set_flow_cookie
from crm.core.config import Settings
from crm.core.db import Database, get_db
from crm.core.errors import ApiError
from crm.mail.google import oauth, service
from crm.mail.graph.provider import MailConnectError
from crm.security.csrf import require_same_origin_navigation
from crm.tenant.context import OrgContextDep, no_support_session
from crm.tenant.endpoints import NO_RECORD_INPUT, org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import org_tx
from crm.worker.jobs.gmail_sync import job_id_for
from crm.worker.queue import JobQueue, get_queue

logger = logging.getLogger("crm.mail.google")

# A support session (#33) never touches a mailbox.
router = org_router(tags=["mail"], dependencies=[Depends(no_support_session)])
callback_router = APIRouter(prefix="/mail/google", tags=["mail"])

OWN = "the caller's own Gmail mailbox in the caller's own organization; no record ids as input"
SettingsDep = Annotated[Settings, Depends(get_settings_dep)]
DbDep = Annotated[Database, Depends(get_db)]
QueueDep = Annotated[JobQueue, Depends(get_queue)]


@org_endpoint(
    router,
    "GET",
    "/mail/google",
    permission="records.read",
    kind="read",
    isolation=NO_RECORD_INPUT,
    reason=OWN,
)
async def gmail_card(ctx: OrgContextDep, settings: SettingsDep) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        return await service.card(conn, settings, ctx.user.id, ctx.org.id)


@org_endpoint(
    router,
    "GET",
    "/mail/google/connect",
    permission="records.read",
    kind="read",
    isolation=NO_RECORD_INPUT,
    reason=OWN,
)
async def connect(ctx: OrgContextDep, settings: SettingsDep, request: Request) -> RedirectResponse:
    # A GET, so the CSRF middleware does not see it; but the flow it starts ends by linking
    # the caller's mailbox in this organization. Only our own "Anslut Gmail" button may
    # start it, never a link on another site.
    require_same_origin_navigation(request, settings.app_base_url, "mail/google/connect")
    try:
        url, flow = await service.start(
            ctx.db,
            settings,
            user_id=ctx.user.id,
            user_email=ctx.user.email,
            org_id=ctx.org.id,
            org_slug=ctx.org.slug,
        )
    except MailConnectError as error:
        return RedirectResponse(
            f"{service.settings_path(ctx.org.slug)}?gmail_error={error.code}", status_code=302
        )
    response = RedirectResponse(url, status_code=302)
    set_flow_cookie(response, settings, flow.nonce, path=oauth.COOKIE_PATH)
    return response


@org_endpoint(
    router,
    "POST",
    "/mail/google/link",
    permission="records.read",
    kind="write",
    isolation=NO_RECORD_INPUT,
    reason=OWN,
)
async def link_here(ctx: OrgContextDep, settings: SettingsDep) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        return await service.link_here(conn, settings, ctx.user.id, ctx.org.id)


@org_endpoint(
    router,
    "POST",
    "/mail/google/disconnect",
    permission="records.read",
    kind="write",
    isolation=NO_RECORD_INPUT,
    reason=OWN,
)
async def disconnect(ctx: OrgContextDep, settings: SettingsDep) -> dict[str, Any]:
    await service.disconnect(ctx.db, settings, ctx.user.id, ctx.org.id)
    return {**service.NOT_CONNECTED, "available": oauth.is_enabled(settings)}


@org_endpoint(
    router,
    "POST",
    "/mail/google/sync",
    permission="records.read",
    kind="write",
    isolation=NO_RECORD_INPUT,
    reason=OWN,
)
async def sync_now(ctx: OrgContextDep, settings: SettingsDep, queue: QueueDep) -> dict[str, Any]:
    if not oauth.is_enabled(settings):
        raise ApiError(409, "mailbox_not_active")
    async with org_tx(ctx) as conn:
        account_id = await service.request_sync(conn, ctx.user.id)
    return {"queued": await _enqueue(queue, account_id, ctx.user.id)}


async def _enqueue(queue: JobQueue, account_id: Any, user_id: Any) -> bool:
    try:
        await queue.enqueue(
            "gmail_sync_mailbox",
            org_id=None,
            mail_account_id=str(account_id),
            user_id=str(user_id),
            _job_id=job_id_for(account_id),
        )
    except Exception:  # the next tick syncs the mailbox anyway
        logger.warning("could not enqueue a gmail sync")
        return False
    return True


def _redirect(outcome: service.Outcome, settings: Settings) -> RedirectResponse:
    if outcome.slug is None:
        target = f"/?gmail_error={outcome.code}"
    elif outcome.code == "connected":
        target = f"{service.settings_path(outcome.slug)}?gmail=connected"
    else:
        target = f"{service.settings_path(outcome.slug)}?gmail_error={outcome.code}"
    response = RedirectResponse(target, status_code=302)
    clear_flow_cookie(response, settings, path=oauth.COOKIE_PATH)
    return response


@callback_router.get("/callback")
async def callback(
    request: Request,
    user: Annotated[CurrentUser, Depends(require_user)],
    db: DbDep,
    settings: SettingsDep,
    queue: QueueDep,
    state: str = "",
    code: str = "",
    error: str = "",
) -> RedirectResponse:
    cookie = request.cookies.get(COOKIE_NAME)
    if error or not code:
        # Still consume the state: it is single use, and it tells where to go back to.
        slug = await service.abandon(
            db, settings, session_user_id=user.id, state=state, cookie=cookie
        )
        reason = "cancelled" if error == "access_denied" else "failed"
        logger.info("gmail connect refused by google", extra={"reason": reason})
        return _redirect(service.Outcome(slug, reason), settings)
    try:
        outcome = await service.complete(
            db, settings, session_user_id=user.id, state=state, cookie=cookie, code=code
        )
    except StateInvalid as invalid:
        logger.info("gmail connect state rejected", extra={"reason": invalid.reason})
        outcome = service.Outcome(None, "state_invalid")
    except ApiError as api_error:
        outcome = service.Outcome(None, api_error.code)
    if outcome.code == "connected" and outcome.account_id is not None:
        # The first sync (the last 30 days) starts now rather than at the next tick.
        await _enqueue(queue, outcome.account_id, user.id)
    return _redirect(outcome, settings)
