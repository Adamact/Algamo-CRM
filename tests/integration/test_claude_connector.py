"""The Claude connector end to end (#391): registration, PKCE, the consent page, tokens,
the MCP endpoint with the SDK's own client, revocation and isolation. Fictional data
only (R2): example.com addresses, "Ängsbacka AB" in both organizations."""

import base64
import hashlib
import json
import secrets
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import timedelta
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import httpx2
import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client

from crm.core import clock
from crm.worker.jobs.cleanup_auth import purge_mcp
from integration.conftest import AppConnection
from integration.tenancy import add_member, create_org, create_user, in_context, sign_in

pytestmark = pytest.mark.integration

BASE = "http://localhost:5173"
CALLBACK = "https://claude.ai/api/mcp/auth_callback"
TOOLS = {
    "search",
    "get_company",
    "get_contact",
    "get_deal",
    "get_quote",
    "list_pipelines",
    "list_deals",
    "list_tasks",
    "list_follow_ups",
    "get_timeline",
    "get_notes",
}


@pytest.fixture(autouse=True)
def _keyring(monkeypatch: pytest.MonkeyPatch) -> None:
    # Confidential clients' secrets are encrypted; before the `app` fixture builds the app.
    monkeypatch.setenv("TOKEN_ENCRYPTION_KEYS", Fernet.generate_key().decode())


@dataclass
class World:
    a: uuid.UUID
    b: uuid.UUID
    member: uuid.UUID
    admin: uuid.UUID
    a_company: uuid.UUID
    b_company: uuid.UUID


async def _company(owner: AppConnection, org: uuid.UUID) -> uuid.UUID:
    async with in_context(owner, org_id=org):
        cur = await owner.execute(
            "insert into companies (organization_id, name, status, city)"
            " values (%s, 'Ängsbacka AB', 'lead', 'Exempelstad') returning id",
            (org,),
        )
        row = await cur.fetchone()
    assert row is not None
    return uuid.UUID(str(row["id"]))


async def set_enabled(owner: AppConnection, org: uuid.UUID, enabled: bool) -> None:
    async with in_context(owner, org_id=org):
        await owner.execute(
            "update organizations set settings = jsonb_set(settings, '{claudeConnector}',"
            " %s::jsonb, true) where id = %s",
            (json.dumps({"enabled": enabled}), org),
        )


@pytest.fixture
async def world(owner_conn: AppConnection) -> World:
    a = await create_org(owner_conn, "Testbolaget A")
    b = await create_org(owner_conn, "Testbolaget B")
    member = await create_user(owner_conn)
    admin = await create_user(owner_conn)
    await add_member(owner_conn, a, member, role="member")
    await add_member(owner_conn, b, member, role="member")
    await add_member(owner_conn, a, admin, role="admin")
    await set_enabled(owner_conn, a, True)
    return World(a, b, member, admin, await _company(owner_conn, a), await _company(owner_conn, b))


def pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
    return verifier, challenge.decode().rstrip("=")


@dataclass
class Registered:
    client_id: str
    client_secret: str


async def register(client: httpx.AsyncClient, redirect: str = CALLBACK) -> httpx.Response:
    return await client.post(
        "/api/mcp/oauth/register",
        json={
            "client_name": "Claude",
            "redirect_uris": [redirect],
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "token_endpoint_auth_method": "client_secret_post",
        },
    )


async def start(
    client: httpx.AsyncClient, reg: Registered, challenge: str, state: str = "st-1"
) -> httpx.Response:
    return await client.get(
        "/api/mcp/oauth/authorize",
        params={
            "response_type": "code",
            "client_id": reg.client_id,
            "redirect_uri": CALLBACK,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": state,
            "scope": "crm.read",
            "resource": f"{BASE}/api/mcp",
        },
    )


async def token_request(client: httpx.AsyncClient, reg: Registered, **form: str) -> httpx.Response:
    return await client.post(
        "/api/mcp/oauth/token",
        data={"client_id": reg.client_id, "client_secret": reg.client_secret, **form},
    )


@dataclass
class Connection:
    reg: Registered
    access: str
    refresh: str


async def connect(
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    user: uuid.UUID,
    org: uuid.UUID,
) -> Connection:
    """What Claude and the member do: register, authorize, approve, exchange the code."""
    response = await register(client)
    assert response.status_code == 201, response.text
    body = response.json()
    reg = Registered(body["client_id"], body["client_secret"])
    verifier, challenge = pkce()
    response = await start(client, reg, challenge)
    assert response.status_code == 302, response.text
    location = urlsplit(response.headers["location"])
    assert f"{location.scheme}://{location.netloc}{location.path}" == f"{BASE}/connect/claude"
    request = parse_qs(location.query)["request"][0]

    await sign_in(app_conn, client, user)
    details = await client.post("/api/claude-connector/consent", json={"request": request})
    assert details.status_code == 200, details.text
    approved = await client.post(
        "/api/claude-connector/consent/approve",
        json={"request": request, "organization_id": str(org)},
    )
    assert approved.status_code == 200, approved.text
    redirect = urlsplit(approved.json()["redirect_url"])
    assert f"{redirect.scheme}://{redirect.netloc}{redirect.path}" == CALLBACK
    query = parse_qs(redirect.query)
    assert query["state"] == ["st-1"]
    client.cookies.clear()

    response = await token_request(
        client,
        reg,
        grant_type="authorization_code",
        code=query["code"][0],
        redirect_uri=CALLBACK,
        code_verifier=verifier,
        resource=f"{BASE}/api/mcp",
    )
    assert response.status_code == 200, response.text
    tokens = response.json()
    assert (tokens["token_type"], tokens["scope"]) == ("Bearer", "crm.read")
    return Connection(reg, tokens["access_token"], tokens["refresh_token"])


@asynccontextmanager
async def mcp_session(app: FastAPI, access: str) -> AsyncIterator[ClientSession]:
    """The SDK's own client, over the app in process."""
    http = httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app),
        base_url="http://test",
        headers={"Authorization": f"Bearer {access}"},
    )
    async with (
        http,
        streamable_http_client("http://test/api/mcp", http_client=http) as (read, write),
        ClientSession(read, write) as session,
    ):
        await session.initialize()
        yield session


async def call(session: ClientSession, tool: str, **arguments: Any) -> tuple[bool, Any]:
    result = await session.call_tool(tool, arguments)
    text = result.content[0].text  # type: ignore[union-attr]
    if result.is_error:
        return True, text
    return False, json.loads(text)


async def mcp_status(client: httpx.AsyncClient, access: str) -> int:
    response = await client.post(
        "/api/mcp",
        headers={
            "Authorization": f"Bearer {access}",
            "Accept": "application/json, text/event-stream",
        },
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
    )
    return response.status_code


# --- the whole flow -----------------------------------------------------------------------


async def test_claude_connects_and_reads_only_its_organization(
    app: FastAPI, client: httpx.AsyncClient, app_conn: AppConnection, world: World
) -> None:
    conn = await connect(client, app_conn, world.member, world.a)
    async with mcp_session(app, conn.access) as session:
        listed = await session.list_tools()
        assert {tool.name for tool in listed.tools} == TOOLS
        assert all(tool.annotations and tool.annotations.read_only_hint for tool in listed.tools)

        error, found = await call(session, "search", query="Ängsbacka")
        assert not error
        assert [c["id"] for c in found["companies"]] == [str(world.a_company)]

        error, company = await call(session, "get_company", id=str(world.a_company))
        assert not error and company["company"]["name"] == "Ängsbacka AB"

        # B's company: the member is a member of B too, but this grant is for A.
        error, message = await call(session, "get_company", id=str(world.b_company))
        assert error and "not found" in message

        for tool, arguments in (
            ("list_pipelines", {}),
            ("list_deals", {"owner": "me"}),
            ("list_tasks", {"scope": "all"}),
            ("list_follow_ups", {"scope": "mine"}),
            ("get_timeline", {"entity_type": "company", "id": str(world.a_company)}),
            ("get_notes", {"entity_type": "company", "id": str(world.a_company)}),
        ):
            error, result = await call(session, tool, **arguments)
            assert not error, (tool, result)

    async with in_context(app_conn, org_id=world.a):
        cur = await app_conn.execute(
            "select action, metadata ->> 'tool' as tool, actor_user_id from audit_log"
            " where organization_id = %s and action like 'mcp%%' order by occurred_at",
            (world.a,),
        )
        rows = await cur.fetchall()
    assert rows[0]["action"] == "mcp_grant.created"
    called = [row["tool"] for row in rows if row["action"] == "mcp.tool_called"]
    assert "search" in called and "get_company" in called
    assert {row["actor_user_id"] for row in rows} == {world.member}


async def test_without_a_token_the_endpoint_points_to_its_metadata(
    client: httpx.AsyncClient,
) -> None:
    response = await client.post(
        "/api/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    )
    assert response.status_code == 401
    prm_url = f"{BASE}/.well-known/oauth-protected-resource/api/mcp"
    assert f'resource_metadata="{prm_url}"' in response.headers["www-authenticate"]

    prm = (await client.get("/.well-known/oauth-protected-resource/api/mcp")).json()
    assert prm["resource"] == f"{BASE}/api/mcp"
    assert prm["authorization_servers"] == [f"{BASE}/api/mcp/oauth"]

    for path in (
        "/.well-known/oauth-authorization-server/api/mcp/oauth",
        "/api/mcp/oauth/.well-known/oauth-authorization-server",
        "/.well-known/oauth-authorization-server",
    ):
        metadata = (await client.get(path)).json()
        assert metadata["issuer"] == f"{BASE}/api/mcp/oauth"
        assert metadata["registration_endpoint"] == f"{BASE}/api/mcp/oauth/register"
        assert metadata["code_challenge_methods_supported"] == ["S256"]

    assert await mcp_status(client, "mcpat_" + "x" * 43) == 401


async def test_a_redirect_uri_outside_the_allowlist_is_refused(
    client: httpx.AsyncClient,
) -> None:
    response = await register(client, "https://angripare.example.com/callback")
    assert response.status_code == 400
    assert response.json()["error"] == "invalid_redirect_uri"

    body = (await register(client)).json()
    reg = Registered(body["client_id"], body["client_secret"])
    _, challenge = pkce()
    response = await client.get(
        "/api/mcp/oauth/authorize",
        params={
            "response_type": "code",
            "client_id": reg.client_id,
            "redirect_uri": "https://angripare.example.com/callback",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        },
    )
    # Never redirected to an unregistered URI.
    assert response.status_code == 400
    assert "location" not in response.headers


async def test_the_member_can_say_no(
    client: httpx.AsyncClient, app_conn: AppConnection, world: World
) -> None:
    body = (await register(client)).json()
    reg = Registered(body["client_id"], body["client_secret"])
    _, challenge = pkce()
    location = urlsplit((await start(client, reg, challenge)).headers["location"])
    request = parse_qs(location.query)["request"][0]
    await sign_in(app_conn, client, world.member)

    details = (await client.post("/api/claude-connector/consent", json={"request": request})).json()
    assert details["client_name"] == "Claude"
    assert details["redirect_host"] == "claude.ai"
    assert {o["id"]: o["enabled"] for o in details["organizations"]} == {
        str(world.a): True,
        str(world.b): False,
    }

    # Not switched on in B.
    refused = await client.post(
        "/api/claude-connector/consent/approve",
        json={"request": request, "organization_id": str(world.b)},
    )
    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "claude_connector_disabled"

    denied = await client.post("/api/claude-connector/consent/deny", json={"request": request})
    query = parse_qs(urlsplit(denied.json()["redirect_url"]).query)
    assert query == {"error": ["access_denied"], "state": ["st-1"]}
    # Single use.
    again = await client.post("/api/claude-connector/consent", json={"request": request})
    assert again.status_code == 404


# --- tokens -------------------------------------------------------------------------------


async def test_refresh_tokens_rotate_and_a_reused_one_revokes_the_grant(
    client: httpx.AsyncClient, app_conn: AppConnection, world: World
) -> None:
    conn = await connect(client, app_conn, world.member, world.a)
    first = await token_request(
        client, conn.reg, grant_type="refresh_token", refresh_token=conn.refresh
    )
    assert first.status_code == 200, first.text
    renewed = first.json()
    assert renewed["refresh_token"] != conn.refresh
    assert await mcp_status(client, renewed["access_token"]) == 200

    reused = await token_request(
        client, conn.reg, grant_type="refresh_token", refresh_token=conn.refresh
    )
    assert reused.status_code == 400
    assert reused.json()["error"] == "invalid_grant"
    # The whole grant: the renewed tokens stop working too.
    assert await mcp_status(client, renewed["access_token"]) == 401
    again = await token_request(
        client, conn.reg, grant_type="refresh_token", refresh_token=renewed["refresh_token"]
    )
    assert again.status_code == 400

    async with in_context(app_conn, org_id=world.a):
        cur = await app_conn.execute(
            "select revoke_reason from mcp_grants where organization_id = %s", (world.a,)
        )
        assert [row["revoke_reason"] for row in await cur.fetchall()] == ["token_reuse"]


async def test_a_code_works_once(
    client: httpx.AsyncClient, app_conn: AppConnection, world: World
) -> None:
    body = (await register(client)).json()
    reg = Registered(body["client_id"], body["client_secret"])
    verifier, challenge = pkce()
    location = urlsplit((await start(client, reg, challenge)).headers["location"])
    request = parse_qs(location.query)["request"][0]
    await sign_in(app_conn, client, world.member)
    approved = await client.post(
        "/api/claude-connector/consent/approve",
        json={"request": request, "organization_id": str(world.a)},
    )
    code = parse_qs(urlsplit(approved.json()["redirect_url"]).query)["code"][0]
    client.cookies.clear()

    wrong = await token_request(
        client,
        reg,
        grant_type="authorization_code",
        code=code,
        redirect_uri=CALLBACK,
        code_verifier="fel-" + verifier,
    )
    assert wrong.status_code == 400
    form = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": CALLBACK,
        "code_verifier": verifier,
    }
    first = await token_request(client, reg, **form)
    assert first.status_code == 200, first.text
    second = await token_request(client, reg, **form)
    assert second.status_code == 400
    assert await mcp_status(client, first.json()["access_token"]) == 401


async def test_switching_off_and_leaving_stop_the_tokens(
    client: httpx.AsyncClient, app_conn: AppConnection, owner_conn: AppConnection, world: World
) -> None:
    member = await connect(client, app_conn, world.member, world.a)
    admin = await connect(client, app_conn, world.admin, world.a)
    assert await mcp_status(client, member.access) == 200

    # A removed member: refused at once, while the admin's connection still works.
    async with in_context(owner_conn, org_id=world.a):
        await owner_conn.execute(
            "update memberships set status = 'deactivated' where organization_id = %s"
            " and user_id = %s",
            (world.a, world.member),
        )
    assert await mcp_status(client, member.access) == 401
    assert await mcp_status(client, admin.access) == 200

    await sign_in(app_conn, client, world.admin)
    org = (await client.get("/api/me/organizations")).json()
    slug = next(o["slug"] for o in org["organizations"] if o["id"] == str(world.a))
    switched = await client.put(f"/api/o/{slug}/claude-connector", json={"enabled": False})
    assert switched.status_code == 200, switched.text
    assert switched.json()["revoked"] == 2
    assert switched.json()["grants"] == []
    assert await mcp_status(client, admin.access) == 401


async def test_members_revoke_their_own_and_admins_anyones(
    client: httpx.AsyncClient, app_conn: AppConnection, owner_conn: AppConnection, world: World
) -> None:
    other = await create_user(owner_conn)
    await add_member(owner_conn, world.a, other, role="read_only")
    mine = await connect(client, app_conn, world.member, world.a)
    theirs = await connect(client, app_conn, other, world.a)
    # A read_only member can use it.
    assert await mcp_status(client, theirs.access) == 200

    await sign_in(app_conn, client, world.member)
    orgs = (await client.get("/api/me/organizations")).json()["organizations"]
    slug = next(o["slug"] for o in orgs if o["id"] == str(world.a))
    overview = (await client.get(f"/api/o/{slug}/claude-connector")).json()
    assert overview["enabled"] is True and overview["can_manage"] is False
    assert overview["url"] == f"{BASE}/api/mcp"
    [own] = overview["grants"]
    assert own["user"]["id"] == str(world.member)

    async with in_context(app_conn, org_id=world.a):
        cur = await app_conn.execute("select id from mcp_grants where user_id = %s", (other,))
        row = await cur.fetchone()
    assert row is not None
    # Someone else's: as unknown.
    response = await client.post(f"/api/o/{slug}/claude-connector/grants/{row['id']}/revoke")
    assert response.status_code == 404
    # Only admins switch.
    response = await client.put(f"/api/o/{slug}/claude-connector", json={"enabled": False})
    assert response.status_code == 403

    response = await client.post(f"/api/o/{slug}/claude-connector/grants/{own['id']}/revoke")
    assert response.status_code == 200
    assert await mcp_status(client, mine.access) == 401

    client.cookies.clear()
    await sign_in(app_conn, client, world.admin)
    overview = (await client.get(f"/api/o/{slug}/claude-connector")).json()
    assert [g["user"]["id"] for g in overview["grants"]] == [str(other)]
    response = await client.post(f"/api/o/{slug}/claude-connector/grants/{row['id']}/revoke")
    assert response.status_code == 200
    assert await mcp_status(client, theirs.access) == 401


async def test_the_cleanup_job_purges_tokens_and_revokes_dead_grants(
    app: FastAPI,
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    owner_conn: AppConnection,
    world: World,
) -> None:
    live = await connect(client, app_conn, world.member, world.a)
    spare = await register(client)
    assert spare.status_code == 201, spare.text
    spare_id = spare.json()["client_id"]

    # Nothing is due yet: the connection keeps working.
    await purge_mcp(app.state.db, clock.now())
    assert await mcp_status(client, live.access) == 200

    # A month later the refresh token has expired too: the tokens go, the grant is revoked
    # ("expired") and the registration that never got a grant is deleted.
    result = await purge_mcp(app.state.db, clock.now() + timedelta(days=31))
    assert result["mcp_grants"] >= 1
    assert await mcp_status(client, live.access) == 401
    async with in_context(app_conn, org_id=world.a):
        cur = await app_conn.execute(
            "select revoke_reason, revoked_by_user_id from mcp_grants where user_id = %s",
            (world.member,),
        )
        grant = await cur.fetchone()
        cur = await app_conn.execute(
            "select count(*) as n from mcp_tokens where organization_id = %s", (world.a,)
        )
        tokens = await cur.fetchone()
        cur = await app_conn.execute(
            "select metadata ->> 'reason' as reason, metadata -> 'scopes' as scopes,"
            " actor_user_id from audit_log"
            " where organization_id = %s and action = 'mcp_grant.revoked'",
            (world.a,),
        )
        audit = await cur.fetchall()
    assert grant is not None and dict(grant) == {
        "revoke_reason": "expired",
        "revoked_by_user_id": None,
    }
    assert tokens is not None and tokens["n"] == 0
    assert [(row["reason"], row["scopes"], row["actor_user_id"]) for row in audit] == [
        ("expired", ["crm.read"], None)
    ]
    cur = await owner_conn.execute(
        "select client_id from mcp_oauth_clients where client_id = any(%s)",
        ([live.reg.client_id, spare_id],),
    )
    assert [row["client_id"] for row in await cur.fetchall()] == [live.reg.client_id]
