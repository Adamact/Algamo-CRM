"""Test-only login: sign in as an existing active user by email, without a password.

The router is only mounted when `test_login_enabled(settings)` (APP_ENV development, test
or staging AND ENABLE_TEST_LOGIN=true); otherwise the route does not exist (404).
Production with ENABLE_TEST_LOGIN=true refuses to start (crm.core.config).

On staging a request must also carry `X-CRM-Staging-Gate` with STAGING_GATE_SECRET, which
nginx adds only behind basic auth: a process on the server that calls uvicorn on
127.0.0.1 directly gets 403 (security review 2026-12-12).
"""

import hmac
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field

from crm.auth import sessions, users
from crm.auth.deps import get_settings_dep
from crm.auth.events import emit_auth_event
from crm.core.config import Settings
from crm.core.db import Database, get_db
from crm.core.errors import ApiError

router = APIRouter(prefix="/test", tags=["test"])

GATE_HEADER = "x-crm-staging-gate"


def passed_staging_gate(request: Request, settings: Settings) -> bool:
    """Outside staging there is no gate. On staging: the header nginx adds behind basic
    auth, compared in constant time; no secret configured means no test login."""
    if settings.app_env != "staging":
        return True
    secret = settings.staging_gate_secret
    presented = request.headers.get(GATE_HEADER)
    if secret is None or not secret.get_secret_value() or presented is None:
        return False
    return hmac.compare_digest(presented.encode(), secret.get_secret_value().encode())


class TestLoginBody(BaseModel):
    email: str = Field(min_length=1, max_length=320)


@router.post("/login", status_code=204)
async def test_login(
    body: TestLoginBody,
    request: Request,
    db: Annotated[Database, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings_dep)],
) -> Response:
    if not passed_staging_gate(request, settings):
        emit_auth_event("auth.sign_in_denied", None, reason="staging_gate", method="test")
        raise ApiError(403, "forbidden")
    async with db.transaction() as conn:
        user = await users.get_by_email(conn, body.email)
        if user is None or not user.is_active:
            emit_auth_event(
                "auth.sign_in_denied", user.id if user else None, reason="test", method="test"
            )
            raise ApiError(401, "invalid_credentials")
        await users.record_login(conn, user.id)
        token = await sessions.create_session(
            conn,
            user.id,
            "test",
            user_agent=request.headers.get("user-agent"),
            ip=request.client.host if request.client else None,
        )
    emit_auth_event("auth.sign_in", user.id, method="test")
    response = Response(status_code=204)
    sessions.set_session_cookie(response, settings, token)
    return response
