"""Fortnox, read only (#129), end to end with Fortnox mocked: the flag, the OAuth round
trip, encrypted tokens, rotation under concurrency, a refused refresh, disconnecting, the
keep-alive job and organization isolation."""

import asyncio
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import timedelta
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI

from crm.core import clock
from crm.core.config import get_settings
from crm.core.db import Database
from crm.integrations.fortnox import tokens as fortnox_tokens
from crm.integrations.fortnox.oauth import FortnoxOAuth
from crm.main import create_app
from crm.security.csrf import CSRF_HEADER

from .conftest import AppConnection, HarnessDatabase
from .tenancy import add_member, create_org, create_user, in_context, sign_in

pytestmark = pytest.mark.integration


class FakeFortnox:
    """Fortnox's token, revoke and company endpoints. Refresh tokens are single use, as in
    Fortnox: reusing one answers `invalid_grant`."""

    def __init__(self) -> None:
        self.valid_refresh: set[str] = set()
        self.refreshes = 0
        self.revoked: list[str] = []
        self.refuse_refresh = False
        self.company_status = 200

    def _pair(self) -> dict[str, Any]:
        refresh = "fiktiv-refresh-" + uuid.uuid4().hex
        self.valid_refresh.add(refresh)
        return {
            "access_token": "fiktiv-access-" + uuid.uuid4().hex,
            "refresh_token": refresh,
            "expires_in": 3600,
            "scope": "article companyinformation customer invoice",
            "token_type": "bearer",
        }

    def handle(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/oauth-v1/token":
            assert request.method == "POST"
            assert request.headers["Authorization"].startswith("Basic ")
            form = parse_qs(request.content.decode())
            if form["grant_type"] == ["authorization_code"]:
                assert form["code_verifier"][0]
                return httpx.Response(200, json=self._pair())
            self.refreshes += 1
            token = form["refresh_token"][0]
            if self.refuse_refresh or token not in self.valid_refresh:
                return httpx.Response(400, json={"error": "invalid_grant"})
            self.valid_refresh.discard(token)
            return httpx.Response(200, json=self._pair())
        if request.url.path == "/oauth-v1/revoke":
            self.revoked.append(parse_qs(request.content.decode())["token"][0])
            return httpx.Response(200, json={"revoked": True})
        if request.url.path == "/3/companyinformation":
            assert request.method == "GET"
            if self.company_status != 200:
                return httpx.Response(
                    self.company_status,
                    json={"ErrorInformation": {"error": 1, "message": "x", "code": 2001101}},
                )
            return httpx.Response(
                200,
                json={
                    "CompanyInformation": {
                        "CompanyName": "Exempelbolaget AB",
                        "OrganizationNumber": "556000-0000",
                        "DatabaseNumber": 1,
                    }
                },
            )
        return httpx.Response(404)

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)


@pytest.fixture
def fortnox() -> FakeFortnox:
    return FakeFortnox()


@pytest.fixture
async def world(owner_conn: AppConnection) -> dict[str, Any]:
    slug_a, slug_b = f"fa-{uuid.uuid4().hex[:8]}", f"fb-{uuid.uuid4().hex[:8]}"
    org_a = await create_org(owner_conn, "Fortnox A AB", slug_a)
    org_b = await create_org(owner_conn, "Fortnox B AB", slug_b)
    admin = await create_user(owner_conn)
    member = await create_user(owner_conn)
    platform = await create_user(owner_conn)
    for org in (org_a, org_b):
        await add_member(owner_conn, org, admin, role="admin")
        await add_member(owner_conn, org, member)
    return {
        "admin": admin,
        "member": member,
        "platform": platform,
        "a": (org_a, slug_a),
        "b": (org_b, slug_b),
    }


@pytest.fixture
def make_app(
    test_database: HarnessDatabase,
    monkeypatch: pytest.MonkeyPatch,
    fortnox: FakeFortnox,
    world: dict[str, Any],
) -> Callable[..., Any]:
    @asynccontextmanager
    async def factory() -> AsyncIterator[FastAPI]:
        monkeypatch.setenv("DATABASE_URL", test_database.app_url)
        monkeypatch.setenv("FORTNOX_CLIENT_ID", "fiktiv-klient")
        monkeypatch.setenv("FORTNOX_CLIENT_SECRET", "fiktiv-klienthemlighet")
        monkeypatch.setenv("TOKEN_ENCRYPTION_KEYS", Fernet.generate_key().decode())
        monkeypatch.setenv("PLATFORM_ADMIN_USER_IDS", str(world["platform"]))
        get_settings.cache_clear()
        application = create_app()
        application.state.fortnox_transport = fortnox.transport
        async with application.router.lifespan_context(application):
            yield application

    return factory


def _client(app: FastAPI) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
        headers={
            **CSRF_HEADER,
            "Origin": app.state.settings.app_base_url,
            "Sec-Fetch-Site": "same-origin",
        },
    )


async def _enable(
    app: FastAPI, app_conn: AppConnection, platform: uuid.UUID, org: uuid.UUID
) -> None:
    async with _client(app) as client:
        await sign_in(app_conn, client, platform)
        response = await client.put(
            f"/api/admin/organizations/{org}/integrations/fortnox", json={"enabled": True}
        )
        assert response.status_code == 204, response.text


async def _start(client: httpx.AsyncClient, slug: str) -> str:
    response = await client.get(f"/api/o/{slug}/integrations/fortnox/connect")
    assert response.status_code == 302, response.text
    location = response.headers["location"]
    assert location.startswith("https://apps.fortnox.se/oauth-v1/auth?")
    query = parse_qs(urlsplit(location).query)
    assert query["scope"] == ["companyinformation customer invoice article"]
    assert query["access_type"] == ["offline"] and query["code_challenge_method"] == ["S256"]
    assert query["redirect_uri"][0].endswith("/api/integrations/fortnox/callback")
    return query["state"][0]


async def _callback(client: httpx.AsyncClient, state: str, **params: str) -> str:
    response = await client.get(
        "/api/integrations/fortnox/callback", params={"state": state, "code": "kod", **params}
    )
    assert response.status_code == 302
    return response.headers["location"]


async def _connect(app: FastAPI, app_conn: AppConnection, world: dict[str, Any]) -> None:
    _, slug_a = world["a"]
    async with _client(app) as client:
        await sign_in(app_conn, client, world["admin"])
        location = await _callback(client, await _start(client, slug_a))
        assert location == f"/o/{slug_a}/settings/fortnox?fortnox=connected"


async def _row(owner_conn: AppConnection, org: uuid.UUID) -> dict[str, Any] | None:
    async with in_context(owner_conn, org_id=org):
        cur = await owner_conn.execute(
            "select *, row_to_json(c)::text as raw from integration_connections c"
            " where organization_id = %s",
            (org,),
        )
        return await cur.fetchone()


async def _audit(owner_conn: AppConnection, org: uuid.UUID, action: str) -> list[dict[str, Any]]:
    async with in_context(owner_conn, org_id=org):
        cur = await owner_conn.execute(
            "select actor_user_id, actor_type, metadata from audit_log"
            " where organization_id = %s and action = %s",
            (org, action),
        )
        return list(await cur.fetchall())


ORG_ROUTES = (
    ("GET", "/integrations/fortnox"),
    ("GET", "/integrations/fortnox/connect"),
    ("POST", "/integrations/fortnox/disconnect"),
)


async def test_without_the_flag_every_route_is_404_even_for_admins(
    make_app: Callable[..., Any], world: dict[str, Any], app_conn: AppConnection
) -> None:
    _, slug_a = world["a"]
    async with make_app() as app, _client(app) as client:
        for user in (world["admin"], world["member"]):
            await sign_in(app_conn, client, user)
            for method, path in ORG_ROUTES:
                response = await client.request(method, f"/api/o/{slug_a}{path}")
                assert response.status_code == 404, (user, path)
            settings = await client.get(f"/api/o/{slug_a}/settings/sections/integrations")
            assert settings.json() == {"fortnox_enabled": False}


async def test_only_the_platform_admin_sets_the_flag(
    make_app: Callable[..., Any],
    world: dict[str, Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
) -> None:
    org_a, slug_a = world["a"]
    async with make_app() as app:
        async with _client(app) as client:
            await sign_in(app_conn, client, world["admin"])
            refused = await client.put(
                f"/api/admin/organizations/{org_a}/integrations/fortnox", json={"enabled": True}
            )
            assert refused.status_code == 404
            # The generic settings PATCH cannot set a server key.
            await client.patch(
                f"/api/o/{slug_a}/settings/sections/integrations", json={"fortnox_enabled": True}
            )
            assert (await client.get(f"/api/o/{slug_a}/integrations/fortnox")).status_code == 404
        await _enable(app, app_conn, world["platform"], org_a)
        async with _client(app) as client:
            await sign_in(app_conn, client, world["admin"])
            card = await client.get(f"/api/o/{slug_a}/integrations/fortnox")
            assert card.status_code == 200
            assert card.json()["status"] == "not_connected" and card.json()["configured"]
            await sign_in(app_conn, client, world["member"])
            assert (await client.get(f"/api/o/{slug_a}/integrations/fortnox")).status_code == 403
    [row] = await _audit(owner_conn, org_a, "fortnox.enabled")
    assert row["actor_user_id"] == world["platform"]
    async with in_context(owner_conn, org_id=org_a):
        cur = await owner_conn.execute(
            "select field from record_events where organization_id = %s"
            " and entity_type = 'organization' and field = 'settings.integrations'",
            (org_a,),
        )
        assert await cur.fetchall()


async def test_connecting_stores_encrypted_tokens_and_shows_the_company(
    make_app: Callable[..., Any],
    world: dict[str, Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
) -> None:
    org_a, slug_a = world["a"]
    async with make_app() as app:
        await _enable(app, app_conn, world["platform"], org_a)
        await _connect(app, app_conn, world)
        async with _client(app) as client:
            await sign_in(app_conn, client, world["admin"])
            card = await client.get(f"/api/o/{slug_a}/integrations/fortnox")
    body = card.json()
    assert body["status"] == "active"
    assert (body["company_name"], body["organization_number"]) == (
        "Exempelbolaget AB",
        "556000-0000",
    )
    assert "fiktiv-" not in card.text

    row = await _row(owner_conn, org_a)
    assert row is not None and row["status"] == "active"
    assert "fiktiv-access" not in row["raw"] and "fiktiv-refresh" not in row["raw"]
    assert row["access_token_enc"].startswith("gAAAA")  # Fernet
    [audit] = await _audit(owner_conn, org_a, "fortnox.connected")
    assert audit["actor_user_id"] == world["admin"]
    assert "fiktiv" not in str(audit["metadata"])
    async with in_context(owner_conn, org_id=org_a):
        cur = await owner_conn.execute(
            "select field from record_events where entity_type = 'integration_connection'"
            " and entity_id = %s",
            (row["id"],),
        )
        fields = {r["field"] for r in await cur.fetchall()}
    assert not any("token" in (f or "") for f in fields)


@pytest.mark.parametrize("tamper", ["signature", "replay", "other_user"])
async def test_a_tampered_or_replayed_state_stores_nothing(
    make_app: Callable[..., Any],
    world: dict[str, Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
    tamper: str,
) -> None:
    org_a, slug_a = world["a"]
    async with make_app() as app:
        await _enable(app, app_conn, world["platform"], org_a)
        async with _client(app) as client:
            await sign_in(app_conn, client, world["admin"])
            state = await _start(client, slug_a)
            if tamper == "signature":
                body, signature = state.split(".")
                location = await _callback(client, f"{body}.{signature[::-1]}")
            elif tamper == "replay":
                assert (await _callback(client, state)).endswith("?fortnox=connected")
                location = await _callback(client, state)
            else:
                await sign_in(app_conn, client, world["member"])
                location = await _callback(client, state)
    if tamper == "replay":
        assert location == "/?fortnox_error=state_invalid"
        return
    assert "fortnox=connected" not in location
    assert await _row(owner_conn, org_a) is None


async def test_a_missing_licence_stores_nothing(
    make_app: Callable[..., Any],
    world: dict[str, Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
    fortnox: FakeFortnox,
) -> None:
    org_a, slug_a = world["a"]
    fortnox.company_status = 403
    async with make_app() as app:
        await _enable(app, app_conn, world["platform"], org_a)
        async with _client(app) as client:
            await sign_in(app_conn, client, world["admin"])
            location = await _callback(client, await _start(client, slug_a))
    assert location == f"/o/{slug_a}/settings/fortnox?fortnox_error=license_missing"
    assert await _row(owner_conn, org_a) is None


async def test_refresh_rotates_both_tokens_once_under_concurrency(
    make_app: Callable[..., Any],
    world: dict[str, Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
    fortnox: FakeFortnox,
    test_database: HarnessDatabase,
) -> None:
    org_a, _ = world["a"]
    async with make_app() as app:
        await _enable(app, app_conn, world["platform"], org_a)
        await _connect(app, app_conn, world)
        settings = app.state.settings
        before = await _row(owner_conn, org_a)
        assert before is not None
        # Make the access token look expired, so both callers want to refresh.
        async with in_context(owner_conn, org_id=org_a):
            await owner_conn.execute(
                "update integration_connections set access_expires_at = %s where id = %s",
                (clock.now() - timedelta(minutes=1), before["id"]),
            )
        oauth = FortnoxOAuth(settings, fortnox.transport)
        db = Database(test_database.app_url, max_size=4)
        await db.open()
        try:
            first, second = await asyncio.gather(
                fortnox_tokens.get_valid_access_token(db, settings, oauth, org_a),
                fortnox_tokens.get_valid_access_token(db, settings, oauth, org_a),
            )
        finally:
            await db.close()
    assert first == second and first.startswith("fiktiv-access-")
    assert fortnox.refreshes == 1
    after = await _row(owner_conn, org_a)
    assert after is not None and after["status"] == "active"
    assert after["access_token_enc"] != before["access_token_enc"]
    assert after["refresh_token_enc"] != before["refresh_token_enc"]
    assert after["access_expires_at"] > clock.now() + timedelta(minutes=50)


async def test_a_refused_refresh_sets_auth_failed_and_is_audited(
    make_app: Callable[..., Any],
    world: dict[str, Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
    fortnox: FakeFortnox,
    test_database: HarnessDatabase,
) -> None:
    org_a, slug_a = world["a"]
    async with make_app() as app:
        await _enable(app, app_conn, world["platform"], org_a)
        await _connect(app, app_conn, world)
        fortnox.refuse_refresh = True
        db = Database(test_database.app_url, max_size=2)
        await db.open()
        try:
            outcome = await fortnox_tokens.keep_alive(
                db, app.state.settings, FortnoxOAuth(app.state.settings, fortnox.transport), org_a
            )
            with pytest.raises(fortnox_tokens.FortnoxReauthRequired):
                await fortnox_tokens.get_valid_access_token(
                    db, app.state.settings, FortnoxOAuth(app.state.settings), org_a
                )
        finally:
            await db.close()
        async with _client(app) as client:
            await sign_in(app_conn, client, world["admin"])
            card = (await client.get(f"/api/o/{slug_a}/integrations/fortnox")).json()
    assert outcome == "auth_failed"
    assert card["status"] == "auth_failed" and card["last_error"] == "invalid_grant"
    [audit] = await _audit(owner_conn, org_a, "fortnox.refresh_failed")
    assert audit["actor_type"] == "system" and audit["metadata"]["reason"] == "invalid_grant"


async def test_disconnecting_clears_the_tokens_and_revokes(
    make_app: Callable[..., Any],
    world: dict[str, Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
    fortnox: FakeFortnox,
) -> None:
    org_a, slug_a = world["a"]
    async with make_app() as app:
        await _enable(app, app_conn, world["platform"], org_a)
        await _connect(app, app_conn, world)
        async with _client(app) as client:
            await sign_in(app_conn, client, world["admin"])
            response = await client.post(f"/api/o/{slug_a}/integrations/fortnox/disconnect")
            assert response.status_code == 200, response.text
            assert response.json()["status"] == "disconnected"
            again = await client.post(f"/api/o/{slug_a}/integrations/fortnox/disconnect")
            assert again.status_code == 409
    row = await _row(owner_conn, org_a)
    assert row is not None and row["status"] == "disconnected"
    assert row["access_token_enc"] is None and row["refresh_token_enc"] is None
    assert len(fortnox.revoked) == 1
    [audit] = await _audit(owner_conn, org_a, "fortnox.disconnected")
    assert audit["metadata"]["revoked"] is True and audit["actor_user_id"] == world["admin"]


async def test_another_organization_cannot_see_or_use_the_connection(
    make_app: Callable[..., Any],
    world: dict[str, Any],
    app_conn: AppConnection,
    fortnox: FakeFortnox,
    test_database: HarnessDatabase,
) -> None:
    """Org B has the flag too, but never sees org A's row (RLS, as the app role)."""
    (org_a, _), (org_b, slug_b) = world["a"], world["b"]
    async with make_app() as app:
        await _enable(app, app_conn, world["platform"], org_a)
        await _enable(app, app_conn, world["platform"], org_b)
        await _connect(app, app_conn, world)
        async with _client(app) as client:
            await sign_in(app_conn, client, world["admin"])
            card = (await client.get(f"/api/o/{slug_b}/integrations/fortnox")).json()
            assert card["status"] == "not_connected" and card["company_name"] is None
            refused = await client.post(f"/api/o/{slug_b}/integrations/fortnox/disconnect")
            assert refused.status_code == 409
        async with in_context(app_conn, org_id=org_b, user_id=world["admin"]):
            cur = await app_conn.execute(
                "select count(*) as n from integration_connections where organization_id = %s",
                (org_a,),
            )
            assert (await cur.fetchone())["n"] == 0
            cur = await app_conn.execute(
                "update integration_connections set status = 'disconnected',"
                " access_token_enc = null, refresh_token_enc = null where organization_id = %s",
                (org_a,),
            )
            assert cur.rowcount == 0
        db = Database(test_database.app_url, max_size=2)
        await db.open()
        try:
            with pytest.raises(fortnox_tokens.FortnoxReauthRequired):
                await fortnox_tokens.get_valid_access_token(
                    db,
                    app.state.settings,
                    FortnoxOAuth(app.state.settings, fortnox.transport),
                    org_b,
                )
        finally:
            await db.close()


async def test_the_keep_alive_job_refreshes_active_connections(
    make_app: Callable[..., Any],
    world: dict[str, Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
    fortnox: FakeFortnox,
    test_database: HarnessDatabase,
) -> None:
    from crm.worker.jobs.fortnox_tokens import fortnox_tokens as job

    org_a, _ = world["a"]
    async with make_app() as app:
        await _enable(app, app_conn, world["platform"], org_a)
        await _connect(app, app_conn, world)
        before = await _row(owner_conn, org_a)
        db = Database(test_database.app_url, max_size=2)
        await db.open()
        try:
            result = await job(
                {"db": db, "settings": app.state.settings, "fortnox_transport": fortnox.transport}
            )
        finally:
            await db.close()
    assert result["organizations"] >= 1 and result.get("refreshed", 0) >= 1, result
    after = await _row(owner_conn, org_a)
    assert before is not None and after is not None
    assert after["refresh_token_enc"] != before["refresh_token_enc"]
