"""Sign in with Google (#124): `GET /api/auth/google/start` and `/callback`.

The same pattern as Microsoft sign-in (crm.api.auth_microsoft, #7): PKCE, an HMAC-signed
single-use `state` bound to the `crm_oauth` cookie, the OpenID Connect nonce, scopes
`openid email profile` only, and the normal session cookie on success. Both routes are
public (PUBLIC_ROUTES). Every failure ends at `/login?error=<code>`: `no_invitation`
("Du har ingen inbjudan till Älgamo CRM"), `google_unverified_email`,
`google_unverified_domain` (a consumer Google account on an address Google is not
authoritative for, crm.auth.google.email_authoritative), or another
`google_` code the login page shows as "Inloggningen med Google misslyckades"
(`google_state_invalid`, `google_inactive`, `google_failed`, `google_denied`,
`google_unavailable`). Google's error descriptions are never passed on.

Every outcome is in the audit log at platform level: `auth.signed_in` and
`auth.sign_in_failed` with `method: google`, and `auth.identity_linked` when the account
is linked (crm.auth.identities).
"""

from typing import Annotated, Any
from urllib.parse import urlencode
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse

from crm.audit.service import log_platform_audit
from crm.auth import google_sign_in, oauth_state, sessions
from crm.auth.deps import get_settings_dep
from crm.auth.events import emit_auth_event
from crm.auth.google import GoogleClient, GoogleError, build_authorize_url, error_code
from crm.core.config import Settings
from crm.core.db import Database, get_db
from crm.security.ratelimit import rate_limit

# Every start inserts an oauth_states row and every callback calls Google's token endpoint
# with the client secret: limited per IP.
router = APIRouter(
    prefix="/auth/google",
    tags=["auth"],
    dependencies=[Depends(rate_limit("google_auth"))],
)

METHOD = "google"
COOKIE_PATH = oauth_state.GOOGLE_COOKIE_PATH


def login_code(reason: str) -> str:
    """The login page's code for a refusal: `no_invitation`, else `google_<reason>`."""
    if reason == "no_invitation" or reason.startswith("google_"):
        return reason
    return f"google_{reason}"


def get_google(request: Request) -> GoogleClient:
    client: GoogleClient = request.app.state.google
    return client


def _to_login(settings: Settings, code: str) -> RedirectResponse:
    response = RedirectResponse(f"/login?{urlencode({'error': code})}", status_code=302)
    oauth_state.clear_flow_cookie(response, settings, COOKIE_PATH)
    return response


async def _audit(db: Database, action: str, user_id: Any, **metadata: str) -> None:
    async with db.transaction() as conn:
        await log_platform_audit(
            conn,
            action,
            actor_user_id=user_id if isinstance(user_id, UUID) else None,
            metadata={"method": METHOD, **metadata},
            outcome="success" if action == "auth.signed_in" else "denied",
        )


async def _denied(
    db: Database, settings: Settings, reason: str, user_id: object | None = None
) -> RedirectResponse:
    emit_auth_event("auth.sign_in_denied", user_id, reason=reason, method=METHOD)
    await _audit(db, "auth.sign_in_failed", user_id, reason=reason)
    return _to_login(settings, login_code(reason))


@router.get("/start")
async def start(
    db: Annotated[Database, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings_dep)],
    google: Annotated[GoogleClient, Depends(get_google)],
    return_to: str = "/",
) -> RedirectResponse:
    if not google.configured:
        return _to_login(settings, "google_unavailable")
    async with db.transaction() as conn:
        flow = await oauth_state.start_flow(
            conn, settings, "google_sign_in", oauth_state.safe_return_to(return_to)
        )
    url = build_authorize_url(
        settings, state=flow.state, nonce=flow.nonce, code_challenge=flow.code_challenge
    )
    response = RedirectResponse(url, status_code=302)
    oauth_state.set_flow_cookie(response, settings, flow.nonce, COOKIE_PATH)
    return response


@router.get("/callback")
async def callback(
    request: Request,
    db: Annotated[Database, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings_dep)],
    google: Annotated[GoogleClient, Depends(get_google)],
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
) -> RedirectResponse:
    if error:
        return await _denied(db, settings, error_code(error))
    if not code or not state:
        return await _denied(db, settings, "state_invalid")

    # Mark the state used in its own committed transaction before talking to Google, so a
    # replay is rejected even while the first callback is still running.
    try:
        async with db.transaction() as conn:
            flow = await oauth_state.consume_state(
                conn,
                settings,
                state,
                request.cookies.get(oauth_state.COOKIE_NAME),
                "google_sign_in",
            )
    except oauth_state.StateInvalid:
        return await _denied(db, settings, "state_invalid")

    try:
        id_token = await google.exchange_code(code, flow.code_verifier)
        identity = await google.validate_id_token(id_token, flow.nonce)
    except GoogleError:
        return await _denied(db, settings, "google_failed")

    try:
        signed_in = await google_sign_in.resolve(db, identity)
    except google_sign_in.GoogleSignInDenied as denied:
        return await _denied(db, settings, denied.code, denied.user_id)

    async with db.transaction() as conn:
        token = await sessions.create_session(
            conn,
            signed_in.user_id,
            "google",
            user_agent=request.headers.get("user-agent"),
            ip=request.client.host if request.client else None,
        )
        await log_platform_audit(
            conn, "auth.signed_in", actor_user_id=signed_in.user_id, metadata={"method": METHOD}
        )
    emit_auth_event("auth.sign_in", signed_in.user_id, method=METHOD)
    # Joined through an invitation: straight into the (newest) organization.
    target = f"/o/{signed_in.joined_slugs[0]}" if signed_in.joined_slugs else flow.return_to
    response = RedirectResponse(target, status_code=302)
    oauth_state.clear_flow_cookie(response, settings, COOKIE_PATH)
    sessions.set_session_cookie(response, settings, token)
    return response
