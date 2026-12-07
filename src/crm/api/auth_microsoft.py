"""Sign in with Microsoft (#7): `GET /api/auth/microsoft/start` and `/callback`.

Both routes are public (PUBLIC_ROUTES). Every failure ends at `/login?error=<code>` with a
code the login page maps to a Swedish message: `no_account`, `consent_required`,
`unverified_email`, or anything else (`state_invalid`, `inactive`, `microsoft_failed`,
`microsoft_unavailable`) as the generic message. Microsoft's error descriptions are never
passed on.
"""

from typing import Annotated
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse

from crm.auth import identities, oauth_state, sessions, users
from crm.auth.deps import get_settings_dep
from crm.auth.events import emit_auth_event
from crm.auth.microsoft import MicrosoftClient, MicrosoftError, build_authorize_url
from crm.auth.microsoft import consent_error_code as map_error
from crm.core.config import Settings
from crm.core.db import Database, get_db
from crm.security.ratelimit import rate_limit
from crm.tenant.invitation_accept import JoinDenied, join_with_microsoft

# Every start inserts an oauth_states row, and every callback calls Microsoft's token
# endpoint with the client secret: limited per IP.
router = APIRouter(
    prefix="/auth/microsoft",
    tags=["auth"],
    dependencies=[Depends(rate_limit("microsoft_auth"))],
)

METHOD = "microsoft"


def get_microsoft(request: Request) -> MicrosoftClient:
    client: MicrosoftClient = request.app.state.microsoft
    return client


def _to_login(settings: Settings, code: str) -> RedirectResponse:
    response = RedirectResponse(f"/login?{urlencode({'error': code})}", status_code=302)
    oauth_state.clear_flow_cookie(response, settings)
    return response


def _denied(settings: Settings, code: str, reason: str, user_id: object | None = None):
    emit_auth_event("auth.sign_in_denied", user_id, reason=reason, method=METHOD)
    return _to_login(settings, code)


@router.get("/start")
async def start(
    db: Annotated[Database, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings_dep)],
    microsoft: Annotated[MicrosoftClient, Depends(get_microsoft)],
    return_to: str = "/",
) -> RedirectResponse:
    if not microsoft.configured:
        return _to_login(settings, "microsoft_unavailable")
    async with db.transaction() as conn:
        flow = await oauth_state.start_flow(
            conn, settings, "sign_in", oauth_state.safe_return_to(return_to)
        )
    url = build_authorize_url(
        settings,
        purpose="sign_in",
        state=flow.state,
        nonce=flow.nonce,
        code_challenge=flow.code_challenge,
    )
    response = RedirectResponse(url, status_code=302)
    oauth_state.set_flow_cookie(response, settings, flow.nonce)
    return response


@router.get("/callback")
async def callback(
    request: Request,
    db: Annotated[Database, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings_dep)],
    microsoft: Annotated[MicrosoftClient, Depends(get_microsoft)],
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
    error_description: str | None = None,
) -> RedirectResponse:
    if state and _purpose_of(settings, state) == "invite":
        return await _invite_callback(
            request, db, settings, microsoft, code, state, error, error_description
        )
    if error:
        reason = map_error(error, error_description)
        return _denied(settings, reason, reason)
    if not code or not state:
        return _denied(settings, "state_invalid", "state_invalid")

    # Mark the state used in its own committed transaction before talking to Microsoft,
    # so a replay is rejected even while the first callback is still running.
    try:
        async with db.transaction() as conn:
            flow = await oauth_state.consume_state(
                conn, settings, state, request.cookies.get(oauth_state.COOKIE_NAME), "sign_in"
            )
    except oauth_state.StateInvalid:
        return _denied(settings, "state_invalid", "state_invalid")

    try:
        id_token = await microsoft.exchange_code(code, flow.code_verifier)
        identity = await microsoft.validate_id_token(id_token, flow.nonce)
    except MicrosoftError:
        return _denied(settings, "microsoft_failed", "microsoft_failed")

    try:
        async with db.transaction() as conn:
            resolved = await identities.resolve_user(conn, identity)
            await users.record_login(conn, resolved.user.id)
            token = await sessions.create_session(
                conn,
                resolved.user.id,
                "microsoft",
                user_agent=request.headers.get("user-agent"),
                ip=request.client.host if request.client else None,
            )
    except identities.SignInDenied as denied:
        return _denied(settings, denied.reason, denied.reason, denied.user_id)

    emit_auth_event("auth.sign_in", resolved.user.id, method=METHOD)
    response = RedirectResponse(flow.return_to, status_code=302)
    oauth_state.clear_flow_cookie(response, settings)
    sessions.set_session_cookie(response, settings, token)
    return response


def _purpose_of(settings: Settings, state: str) -> str | None:
    try:
        return str(oauth_state.decode_state(settings, state).get("p"))
    except oauth_state.StateInvalid:
        return None


def _to_invite(settings: Settings, code: str, user_id: object | None = None) -> RedirectResponse:
    """Joining failed: back to the invite page (the token waits in the browser)."""
    emit_auth_event("auth.sign_in_denied", user_id, reason=code, method=METHOD)
    response = RedirectResponse(f"/invite-return?{urlencode({'error': code})}", status_code=302)
    oauth_state.clear_flow_cookie(response, settings)
    return response


async def _invite_callback(
    request: Request,
    db: Database,
    settings: Settings,
    microsoft: MicrosoftClient,
    code: str | None,
    state: str,
    error: str | None,
    error_description: str | None,
) -> RedirectResponse:
    """ "Gå med med Microsoft" (#25): link or create the user, accept, sign in."""
    if error:
        reason = map_error(error, error_description)
        # A tenant that blocks consent: the invite page offers a password account.
        return _to_invite(
            settings, "admin_consent_required" if reason == "consent_required" else reason
        )
    if not code:
        return _to_invite(settings, "state_invalid")
    try:
        async with db.transaction() as conn:
            flow = await oauth_state.consume_state(
                conn, settings, state, request.cookies.get(oauth_state.COOKIE_NAME), "invite"
            )
    except oauth_state.StateInvalid:
        return _to_invite(settings, "state_invalid")
    if flow.invitation_id is None:
        return _to_invite(settings, "invitation_invalid")
    try:
        id_token = await microsoft.exchange_code(code, flow.code_verifier)
        identity = await microsoft.validate_id_token(id_token, flow.nonce)
    except MicrosoftError:
        return _to_invite(settings, "microsoft_failed")
    try:
        user_id, accepted = await join_with_microsoft(db, flow.invitation_id, identity)
    except JoinDenied as denied:
        return _to_invite(settings, denied.code)
    async with db.transaction() as conn:
        await users.record_login(conn, user_id)
        token = await sessions.create_session(
            conn,
            user_id,
            "microsoft",
            user_agent=request.headers.get("user-agent"),
            ip=request.client.host if request.client else None,
        )
    emit_auth_event("auth.sign_in", user_id, method=METHOD)
    response = RedirectResponse(f"/o/{accepted.organization_slug}", status_code=302)
    oauth_state.clear_flow_cookie(response, settings)
    sessions.set_session_cookie(response, settings, token)
    return response
