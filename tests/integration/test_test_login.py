"""Test login: sign in as a seeded user without a password, only where enabled."""

import uuid
from collections.abc import AsyncIterator

import httpx
import pytest
from fastapi import FastAPI

from crm.auth import users
from crm.core.config import get_settings
from crm.main import create_app
from crm.security.csrf import CSRF_HEADER

from .conftest import AppConnection, HarnessDatabase

pytestmark = pytest.mark.integration


@pytest.fixture
async def enabled_client(
    test_database: HarnessDatabase, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[httpx.AsyncClient]:
    monkeypatch.setenv("DATABASE_URL", test_database.app_url)
    monkeypatch.setenv("ENABLE_TEST_LOGIN", "true")
    get_settings.cache_clear()
    application: FastAPI = create_app()
    async with application.router.lifespan_context(application):
        transport = httpx.ASGITransport(app=application)
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://test",
            headers={**CSRF_HEADER, "Origin": application.state.settings.app_base_url},
        ) as c:
            yield c


async def _user(conn: AppConnection, *, active: bool = True) -> str:
    email = f"seed-{uuid.uuid4().hex[:8]}@example.com"
    await users.create_user(conn, email=email, display_name="Test", password=None, actor="test")
    if not active:
        await users.deactivate_user(conn, email=email, actor="test")
    return email


async def test_test_login_signs_in_an_active_user(
    enabled_client: httpx.AsyncClient, app_conn: AppConnection
) -> None:
    email = await _user(app_conn)

    response = await enabled_client.post("/api/test/login", json={"email": email})

    assert response.status_code == 204
    session = await enabled_client.get("/api/auth/session")
    assert session.json()["user"]["email"] == email
    cur = await app_conn.execute(
        "select s.auth_method from user_sessions s join users u on u.id = s.user_id"
        " where u.email = %s",
        (email,),
    )
    assert await cur.fetchall() == [{"auth_method": "test"}]


async def test_test_login_refuses_inactive_and_unknown_users(
    enabled_client: httpx.AsyncClient, app_conn: AppConnection
) -> None:
    inactive = await _user(app_conn, active=False)

    for email in (inactive, "nobody@example.com"):
        response = await enabled_client.post("/api/test/login", json={"email": email})
        assert response.status_code == 401
        assert response.json()["error"]["code"] == "invalid_credentials"


async def test_test_login_is_404_when_disabled(
    client: httpx.AsyncClient, app_conn: AppConnection
) -> None:
    email = await _user(app_conn)

    response = await client.post("/api/test/login", json={"email": email})

    assert response.status_code == 404
    assert "set-cookie" not in response.headers
