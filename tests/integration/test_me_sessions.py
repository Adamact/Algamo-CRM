"""The user's own sessions (#107): metadata, listing, revoking one or the others, password
changes, the operator CLI and membership removal in one of two organizations."""

import asyncio
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

import httpx
import psycopg
import pytest
from fastapi import FastAPI
from psycopg.rows import dict_row

from crm import cli
from crm.auth import users
from crm.core.config import get_settings
from crm.security.csrf import CSRF_HEADER

from .conftest import ADMIN_URL, AppConnection, HarnessDatabase, url_for
from .tenancy import add_member, create_org

pytestmark = pytest.mark.integration

PASSWORD = "korrekt hästbatteri häftklammer"  # noqa: S105 - fictional test password
NEW_PASSWORD = "ett helt nytt lösenord för test"  # noqa: S105 - fictional test password


@pytest.fixture(autouse=True)
async def _clean(truncate_all: Callable[[], Awaitable[None]]) -> AsyncIterator[None]:
    await truncate_all()
    yield


def _email() -> str:
    return f"user-{uuid.uuid4().hex[:8]}@example.com"


async def _browser(app: FastAPI, agent: str) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=("203.0.113.57", 4711)),
        base_url="http://test",
        headers={
            **CSRF_HEADER,
            "Origin": app.state.settings.app_base_url,
            "User-Agent": agent,
        },
    )


async def _signed_in(app: FastAPI, email: str, agent: str) -> httpx.AsyncClient:
    client = await _browser(app, agent)
    response = await client.post("/api/auth/login", json={"email": email, "password": PASSWORD})
    assert response.status_code == 204, response.text
    return client


def _platform_audit(database: str, action: str) -> list[dict[str, Any]]:
    with psycopg.connect(url_for(ADMIN_URL, database), row_factory=dict_row) as conn:
        return conn.execute(
            "select actor_user_id, actor_type, metadata from audit_log"
            " where organization_id is null and action = %s",
            (action,),
        ).fetchall()


@pytest.fixture
async def anna(app_conn: AppConnection) -> users.User:
    return await users.create_user(
        app_conn, email=_email(), display_name="Anna Berg", password=PASSWORD, actor="test"
    )


async def test_sessions_store_the_ip_prefix_and_user_agent_only(
    app: FastAPI, app_conn: AppConnection, anna: users.User
) -> None:
    client = await _signed_in(app, anna.email, "Firefox on Linux")
    try:
        await client.post("/api/auth/logout")
    finally:
        await client.aclose()

    cur = await app_conn.execute(
        "select row_to_json(s)::text as j, ip_prefix, user_agent, revoked_reason"
        " from user_sessions s where user_id = %s",
        (anna.id,),
    )
    [row] = await cur.fetchall()
    assert row["ip_prefix"] == "203.0.113.0"
    assert row["user_agent"] == "Firefox on Linux"
    assert row["revoked_reason"] == "logout"
    assert "203.0.113.57" not in row["j"]


async def test_users_list_and_end_only_their_own_sessions(
    app: FastAPI, app_conn: AppConnection, anna: users.User, test_database: HarnessDatabase
) -> None:
    laptop = await _signed_in(app, anna.email, "Laptop")
    phone = await _signed_in(app, anna.email, "Phone")
    other = await users.create_user(
        app_conn, email=_email(), display_name="Bo Ek", password=PASSWORD, actor="test"
    )
    stranger = await _signed_in(app, other.email, "Stranger")
    try:
        listed = (await laptop.get("/api/me/sessions")).json()["sessions"]
        assert {s["user_agent"] for s in listed} == {"Laptop", "Phone"}
        assert [s["user_agent"] for s in listed if s["current"]] == ["Laptop"]
        phone_id = next(s["id"] for s in listed if s["user_agent"] == "Phone")

        # Someone else cannot see or end Anna's session.
        assert (await stranger.delete(f"/api/me/sessions/{phone_id}")).status_code == 404
        assert (await phone.get("/api/auth/session")).status_code == 200

        assert (await laptop.delete(f"/api/me/sessions/{phone_id}")).status_code == 204
        assert (await phone.get("/api/auth/session")).status_code == 401
        assert (await laptop.delete(f"/api/me/sessions/{phone_id}")).status_code == 404
        assert (await laptop.get("/api/auth/session")).status_code == 200
    finally:
        for client in (laptop, phone, stranger):
            await client.aclose()

    [audit] = _platform_audit(test_database.name, "auth.session_revoked")
    assert audit["actor_user_id"] == anna.id
    assert audit["metadata"] == {"user_id": str(anna.id), "count": 1}


async def test_revoke_others_keeps_this_device(
    app: FastAPI, anna: users.User, test_database: HarnessDatabase
) -> None:
    here = await _signed_in(app, anna.email, "Here")
    elsewhere = [await _signed_in(app, anna.email, f"Other {n}") for n in range(2)]
    try:
        response = await here.post("/api/me/sessions/revoke-others")
        assert response.json() == {"revoked": 2}
        assert (await here.get("/api/auth/session")).status_code == 200
        for client in elsewhere:
            assert (await client.get("/api/auth/session")).status_code == 401
    finally:
        for client in (here, *elsewhere):
            await client.aclose()
    [audit] = _platform_audit(test_database.name, "auth.sessions_revoked_others")
    assert audit["metadata"]["count"] == 2


async def test_a_password_change_ends_the_sessions(
    app: FastAPI, app_conn: AppConnection, anna: users.User
) -> None:
    client = await _signed_in(app, anna.email, "Laptop")
    try:
        await users.set_password(app_conn, email=anna.email, password=NEW_PASSWORD, actor="test")
        assert (await client.get("/api/auth/session")).status_code == 401
    finally:
        await client.aclose()
    cur = await app_conn.execute(
        "select revoked_reason from user_sessions where user_id = %s", (anna.id,)
    )
    assert [r["revoked_reason"] for r in await cur.fetchall()] == ["password_changed"]


async def test_the_operator_revokes_every_session_with_one_audit_row(
    app: FastAPI,
    anna: users.User,
    test_database: HarnessDatabase,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    clients = [await _signed_in(app, anna.email, f"Device {n}") for n in range(3)]
    monkeypatch.setenv("DATABASE_URL", test_database.app_url)
    get_settings.cache_clear()
    try:
        # The CLI runs its own event loop (asyncio.run): call it from a thread.
        code = await asyncio.to_thread(
            cli.main, ["user-revoke-sessions", "--email", anna.email.upper()]
        )
        assert code == 0
        assert "Revoked 3 session(s)" in capsys.readouterr().out
        for client in clients:
            assert (await client.get("/api/auth/session")).status_code == 401
    finally:
        for client in clients:
            await client.aclose()
    [audit] = _platform_audit(test_database.name, "auth.sessions_revoked_by_operator")
    assert audit["actor_type"] == "system" and audit["actor_user_id"] is None
    assert audit["metadata"] == {"user_id": str(anna.id), "count": 3}
    assert anna.email not in str(audit)


async def test_leaving_one_organization_keeps_access_to_the_other(
    app: FastAPI, owner_conn: AppConnection, anna: users.User
) -> None:
    a_slug, b_slug = f"a-{uuid.uuid4().hex[:8]}", f"b-{uuid.uuid4().hex[:8]}"
    org_a = await create_org(owner_conn, "Exempel A AB", a_slug)
    org_b = await create_org(owner_conn, "Exempel B AB", b_slug)
    await add_member(owner_conn, org_a, anna.id)
    await add_member(owner_conn, org_b, anna.id)
    client = await _signed_in(app, anna.email, "Laptop")
    try:
        assert (await client.get(f"/api/o/{a_slug}/context")).status_code == 200

        from .tenancy import in_context

        async with in_context(owner_conn, org_id=org_a):
            await owner_conn.execute(
                "update memberships set status = 'deactivated' where organization_id = %s"
                " and user_id = %s",
                (org_a, anna.id),
            )

        blocked = await client.get(f"/api/o/{a_slug}/context")
        assert blocked.status_code == 403
        assert blocked.json()["error"]["code"] == "membership_deactivated"
        assert (await client.get(f"/api/o/{b_slug}/context")).status_code == 200
        # Still signed in: the session is untouched while another organization remains.
        assert (await client.get("/api/auth/session")).status_code == 200
    finally:
        await client.aclose()
