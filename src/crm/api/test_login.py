"""Test-only login: sign in as an existing active user by email, without a password.

The router is only mounted when `test_login_enabled(settings)` (APP_ENV development, test
or staging AND ENABLE_TEST_LOGIN=true); otherwise the route does not exist (404).
Production with ENABLE_TEST_LOGIN=true refuses to start (crm.core.config).
"""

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


class TestLoginBody(BaseModel):
    email: str = Field(min_length=1, max_length=320)


@router.post("/login", status_code=204)
async def test_login(
    body: TestLoginBody,
    request: Request,
    db: Annotated[Database, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings_dep)],
) -> Response:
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
