"""Sign in with email and password, sign out, and the current session.

`login` and `options` are public; `logout` and `session` sit behind `require_user`.
"""

import asyncio
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field

from crm.auth import google, microsoft, passwords, sessions, throttle, users
from crm.auth.deps import CurrentUser, get_settings_dep, require_user
from crm.auth.events import emit_auth_event
from crm.auth.platform_admin import is_platform_admin
from crm.core.config import Settings
from crm.core.db import Database, get_db
from crm.core.errors import ApiError
from crm.core.text import normalize_email
from crm.security.ratelimit import rate_limit

public_router = APIRouter(prefix="/auth", tags=["auth"])
router = APIRouter(prefix="/auth", tags=["auth"])


class LoginBody(BaseModel):
    email: str = Field(min_length=1, max_length=320)
    password: str = Field(min_length=1, max_length=1024)


def test_login_enabled(settings: Settings) -> bool:
    """Test login exists only outside production and only when explicitly enabled.
    (Production + ENABLE_TEST_LOGIN=true is already a startup error, see config.)"""
    return settings.enable_test_login and settings.app_env in ("development", "test", "staging")


def client_ip(request: Request) -> str:
    # Behind nginx, uvicorn replaces the peer with X-Forwarded-For from 127.0.0.1 only
    # (`--forwarded-allow-ips`), so this is never a client-supplied header.
    return request.client.host if request.client else "unknown"


def _locked(throttled: "throttle.Throttled") -> ApiError:
    """429 with the minutes to wait ("Försök igen om {minuter} minuter")."""
    return ApiError(
        429,
        "login_locked",
        headers={"Retry-After": str(throttled.minutes * 60)},
        details={"retry_after_minutes": throttled.minutes},
    )


@public_router.get("/options")
async def options(settings: Annotated[Settings, Depends(get_settings_dep)]) -> dict[str, object]:
    """What the login page may offer. Public, contains no user data."""
    return {
        "app_env": settings.app_env,
        "test_login": test_login_enabled(settings),
        "microsoft": microsoft.is_configured(settings),
        "google": google.is_configured(settings),
    }


@public_router.post("/login", status_code=204, dependencies=[Depends(rate_limit("login"))])
async def login(
    body: LoginBody,
    request: Request,
    db: Annotated[Database, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings_dep)],
) -> Response:
    email = normalize_email(body.email)
    ip = client_ip(request)

    async with db.transaction() as conn:
        # Counted as a failure now; a successful sign-in below clears it again.
        throttled, locked = await throttle.begin_attempt(conn, settings, email, ip)
        if throttled is None:
            user = await users.get_by_email(conn, email)
    if throttled is not None:
        # The same answer for real and unknown addresses (#107).
        emit_auth_event("auth.sign_in_denied", reason=f"throttled_{throttled.reason}")
        raise _locked(throttled)

    # argon2 is CPU-bound; keep it off the event loop. Unknown and Microsoft-only users are
    # verified against a dummy hash so timing reveals nothing.
    result = await asyncio.to_thread(
        passwords.verify_password, user.password_hash if user else None, body.password
    )

    if user is None or not result.ok or not user.is_active:
        # The failure was already counted (and committed) by begin_attempt.
        reason = (
            "unknown_user"
            if user is None
            else "no_password"
            if user.password_hash is None
            else "wrong_password"
            if not result.ok
            else "inactive"
        )
        emit_auth_event(
            "auth.sign_in_denied",
            user.id if user else None,
            reason=reason,
            method="password",
        )
        if locked is not None and locked.reason == "account":
            raise _locked(locked)
        raise ApiError(401, "invalid_credentials")

    async with db.transaction() as conn:
        if result.needs_rehash:
            await users.rehash_password(conn, user.id, body.password)
        await users.record_login(conn, user.id)
        await throttle.record_success(conn, settings, email)
        token = await sessions.create_session(
            conn,
            user.id,
            "password",
            user_agent=request.headers.get("user-agent"),
            ip=request.client.host if request.client else None,
        )

    emit_auth_event("auth.sign_in", user.id, method="password")
    response = Response(status_code=204)
    sessions.set_session_cookie(response, settings, token)
    return response


@router.post("/logout", status_code=204)
async def logout(
    current: Annotated[CurrentUser, Depends(require_user)],
    db: Annotated[Database, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings_dep)],
) -> Response:
    async with db.transaction() as conn:
        await sessions.revoke_session(conn, current.session_id)
    emit_auth_event("auth.sign_out", current.id)
    response = Response(status_code=204)
    sessions.clear_session_cookie(response, settings)
    return response


@router.get("/session")
async def session(
    current: Annotated[CurrentUser, Depends(require_user)],
    settings: Annotated[Settings, Depends(get_settings_dep)],
) -> dict[str, object]:
    return {
        "user": {
            "id": str(current.id),
            "email": current.email,
            "display_name": current.display_name,
            "locale": current.locale,
            "ui_font": current.ui_font,
        },
        "app_env": settings.app_env,
        "is_platform_admin": is_platform_admin(current.id, settings),
    }
