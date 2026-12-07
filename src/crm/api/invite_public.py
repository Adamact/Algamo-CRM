"""Joining through an invitation link (#25).

Public (listed in PUBLIC_ROUTES, rate limited per IP):
    GET  /api/invitations/{token}              what the invitation is for
    POST /api/invitations/{token}/register     create a password account and join
    GET  /api/invitations/{token}/microsoft    "Gå med med Microsoft" (OAuth start)
Signed in:
    POST /api/invitations/{token}/accept       join with the current account

Unknown, expired, revoked and used links all answer 404 `invitation_invalid`. The token
is never stored or logged: the audit and access logs keep route templates only.
"""

from typing import Annotated, Any
from urllib.parse import urlencode

import psycopg
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel, Field

from crm.auth import oauth_state, passwords, sessions, users
from crm.auth.deps import CurrentUser, get_settings_dep, require_user
from crm.auth.events import emit_auth_event
from crm.auth.microsoft import MicrosoftClient, build_authorize_url
from crm.core.config import Settings
from crm.core.db import Database, get_db
from crm.core.errors import ApiError
from crm.security.ratelimit import rate_limit
from crm.tenant import invitation_accept as service

LIMITED = [Depends(rate_limit("invite_accept"))]

public_router = APIRouter(prefix="/invitations", tags=["invitations"], dependencies=LIMITED)
router = APIRouter(prefix="/invitations", tags=["invitations"], dependencies=LIMITED)

SettingsDep = Annotated[Settings, Depends(get_settings_dep)]
DbDep = Annotated[Database, Depends(get_db)]


def get_microsoft(request: Request) -> MicrosoftClient:
    client: MicrosoftClient = request.app.state.microsoft
    return client


@public_router.get("/{token}")
async def describe(token: str, db: DbDep, request: Request) -> dict[str, Any]:
    invitation = await service.valid_invitation(db, token)
    microsoft: MicrosoftClient | None = getattr(request.app.state, "microsoft", None)
    return {
        "organization": {
            "name": invitation.organization_name,
            "slug": invitation.organization_slug,
        },
        "role": invitation.role,
        "email": invitation.email,
        "require_email_match": invitation.require_email_match,
        "microsoft": bool(microsoft and microsoft.configured),
    }


class RegisterBody(BaseModel):
    display_name: str = Field(min_length=1, max_length=200)
    password: str = Field(min_length=1, max_length=1024)


@public_router.post("/{token}/register")
async def register(
    token: str, body: RegisterBody, db: DbDep, settings: SettingsDep, request: Request
) -> Any:
    """ "Skapa konto": a password account with the invitation's email, then join."""
    invitation = await service.valid_invitation(db, token)
    try:
        passwords.check_policy(body.password, invitation.email)
    except passwords.PasswordPolicyError as error:
        raise ApiError(422, error.code) from None
    try:
        async with db.transaction() as conn:
            user = await users.create_user(
                conn,
                email=invitation.email,
                display_name=body.display_name,
                password=body.password,
                actor="invitation",
                # Only the link proves anything, and the inviting admin holds it too.
                email_unverified=True,
            )
    except users.UserExistsError:
        # The address already has an account: sign in and accept instead.
        raise ApiError(409, "account_exists") from None
    accepted = await service.accept(
        db, invitation.id, invitation.organization_id, user.id, user.email
    )
    async with db.transaction() as conn:
        await users.record_login(conn, user.id)
        session_token = await sessions.create_session(
            conn,
            user.id,
            "password",
            user_agent=request.headers.get("user-agent"),
            ip=request.client.host if request.client else None,
        )
    emit_auth_event("auth.sign_in", user.id, method="password")
    response = JSONResponse({"organization_slug": accepted.organization_slug})
    sessions.set_session_cookie(response, settings, session_token)
    return response


def to_invite_return(code: str) -> RedirectResponse:
    """Back to the invite page, which kept the token in the browser (sessionStorage)."""
    return RedirectResponse(f"/invite-return?{urlencode({'error': code})}", status_code=302)


@public_router.get("/{token}/microsoft")
async def start_microsoft(
    token: str,
    db: DbDep,
    settings: SettingsDep,
    microsoft: Annotated[MicrosoftClient, Depends(get_microsoft)],
) -> RedirectResponse:
    if not microsoft.configured:
        return to_invite_return("microsoft_unavailable")
    try:
        invitation = await service.valid_invitation(db, token)
    except ApiError:
        return to_invite_return("invitation_invalid")
    async with db.transaction() as conn:
        # The invitation id, never the token, travels with the OAuth state.
        flow = await oauth_state.start_flow(
            conn,
            settings,
            "invite",
            f"/o/{invitation.organization_slug}",
            invitation_id=invitation.id,
        )
    url = build_authorize_url(
        settings,
        purpose="invite",
        state=flow.state,
        nonce=flow.nonce,
        code_challenge=flow.code_challenge,
    )
    response = RedirectResponse(url, status_code=302)
    oauth_state.set_flow_cookie(response, settings, flow.nonce)
    return response


@router.post("/{token}/accept")
async def accept(
    token: str, db: DbDep, user: Annotated[CurrentUser, Depends(require_user)]
) -> dict[str, Any]:
    invitation = await service.valid_invitation(db, token)
    try:
        accepted = await service.accept(
            db, invitation.id, invitation.organization_id, user.id, user.email
        )
    except psycopg.errors.UniqueViolation:
        # A parallel accept of the same invitation won the race.
        raise service.invalid() from None
    return {
        "organization_slug": accepted.organization_slug,
        "already_member": accepted.already_member,
    }
