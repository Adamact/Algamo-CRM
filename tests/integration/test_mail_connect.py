"""Connecting an Outlook mailbox end to end (#69) with Microsoft mocked: the flow stores an
active account, encrypted tokens and a link for that organization only; bad states, send
scopes and accounts without a mailbox store nothing; linking in a second organization
needs no new consent."""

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
from crm.mail.graph.provider import GraphMailProvider
from crm.mail.registry import register_mail_provider, registered_providers
from crm.mail.scopes import CALENDAR_SCOPE, MICROSOFT_MAIL_SCOPES
from crm.main import create_app
from crm.security.csrf import CSRF_HEADER
from crm.security.forbidden_scopes import FORBIDDEN_MAIL_SCOPES

from .conftest import AppConnection, HarnessDatabase
from .tenancy import add_member, create_org, create_user, in_context, sign_in

pytestmark = pytest.mark.integration

GRANTED = " ".join(MICROSOFT_MAIL_SCOPES)
# A send scope, named only through the shared list (R1 scanner, #68).
SEND_SCOPE = "https://graph.microsoft.com/" + FORBIDDEN_MAIL_SCOPES[0]


def microsoft(scope: str = GRANTED, inbox_status: int = 200, oid: str = "oid-123"):
    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/oauth2/v2.0/token"):
            return httpx.Response(
                200,
                json={
                    "access_token": "fiktiv-access-" + uuid.uuid4().hex,
                    "refresh_token": "fiktiv-refresh-" + uuid.uuid4().hex,
                    "expires_in": 3600,
                    "scope": scope,
                },
            )
        if request.url.path == "/v1.0/me":
            return httpx.Response(
                200, json={"id": oid, "displayName": "Anna Berg", "mail": f"{oid}@example.com"}
            )
        if request.url.path == "/v1.0/me/mailFolders/inbox":
            if inbox_status != 200:
                return httpx.Response(inbox_status, json={"error": {"code": "ResourceNotFound"}})
            return httpx.Response(200, json={"id": "inbox"})
        return httpx.Response(404)

    return httpx.MockTransport(handle)


@pytest.fixture
def make_app(test_database: HarnessDatabase, monkeypatch: pytest.MonkeyPatch) -> Callable[..., Any]:
    @asynccontextmanager
    async def factory(transport: httpx.MockTransport) -> AsyncIterator[FastAPI]:
        monkeypatch.setenv("DATABASE_URL", test_database.app_url)
        monkeypatch.setenv("MICROSOFT_CLIENT_ID", "00000000-1111-2222-3333-444444444444")
        monkeypatch.setenv("MICROSOFT_CLIENT_SECRET", "fiktiv-klienthemlighet")
        monkeypatch.setenv("TOKEN_ENCRYPTION_KEYS", Fernet.generate_key().decode())
        get_settings.cache_clear()
        application = create_app()
        previous = registered_providers().get("microsoft")
        register_mail_provider("microsoft", lambda s: GraphMailProvider(s, transport=transport))
        try:
            async with application.router.lifespan_context(application):
                yield application
        finally:
            if previous is not None:
                register_mail_provider("microsoft", previous)

    return factory


@pytest.fixture
async def world(owner_conn: AppConnection) -> dict[str, Any]:
    slug_a, slug_b = f"a-{uuid.uuid4().hex[:8]}", f"b-{uuid.uuid4().hex[:8]}"
    org_a = await create_org(owner_conn, "Post A AB", slug_a)
    org_b = await create_org(owner_conn, "Post B AB", slug_b)
    user = await create_user(owner_conn)
    for org in (org_a, org_b):
        await add_member(owner_conn, org, user)
    return {"user": user, "a": (org_a, slug_a), "b": (org_b, slug_b)}


def _client(app: FastAPI) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
        headers={**CSRF_HEADER, "Origin": app.state.settings.app_base_url},
    )


async def _start(client: httpx.AsyncClient, slug: str, **params: str) -> str:
    response = await client.get(f"/api/o/{slug}/mail/microsoft/connect", params=params or None)
    assert response.status_code == 302, response.text
    location = response.headers["location"]
    assert location.startswith("https://login.microsoftonline.com/common/oauth2/v2.0/authorize")
    return parse_qs(urlsplit(location).query)["state"][0]


async def _callback(client: httpx.AsyncClient, state: str, **params: str) -> str:
    response = await client.get(
        "/api/mail/microsoft/callback", params={"state": state, "code": "kod", **params}
    )
    assert response.status_code == 302
    return response.headers["location"]


async def _stored(owner_conn: AppConnection, user: uuid.UUID) -> dict[str, Any]:
    async with in_context(owner_conn, user_id=user):
        cur = await owner_conn.execute(
            "select id, status, email_address from mail_accounts where user_id = %s"
            " and deleted_at is null",
            (user,),
        )
        accounts = await cur.fetchall()
        cur = await owner_conn.execute(
            "select row_to_json(c)::text as raw from mail_account_credentials c where user_id = %s",
            (user,),
        )
        creds = [r["raw"] for r in await cur.fetchall()]
    return {"accounts": accounts, "credentials": creds}


async def _links(owner_conn: AppConnection, org: uuid.UUID) -> int:
    async with in_context(owner_conn, org_id=org):
        cur = await owner_conn.execute(
            "select count(*) as n from mail_account_org_links where organization_id = %s"
            " and deleted_at is null",
            (org,),
        )
        return (await cur.fetchone())["n"]


async def test_connecting_stores_the_account_tokens_and_one_link(
    make_app: Callable[..., Any],
    world: dict[str, Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
) -> None:
    (org_a, slug_a), (org_b, slug_b) = world["a"], world["b"]
    async with make_app(microsoft()) as app, _client(app) as client:
        await sign_in(app_conn, client, world["user"])
        assert (await client.get(f"/api/o/{slug_a}/mail/account")).json()["state"] == (
            "not_connected"
        )
        location = await _callback(client, await _start(client, slug_a))
        assert location == f"/o/{slug_a}/settings/email?mail=connected"

        card = await client.get(f"/api/o/{slug_a}/mail/account")
        body = card.json()
        assert body["state"] == "connected" and body["linked_here"] is True
        assert body["account"]["email_address"] == "oid-123@example.com"
        assert not any("token" in key for key in str(body).split("'"))
        assert "access" not in card.text and "refresh" not in card.text

        # Not visible in org B until it is linked there.
        other = (await client.get(f"/api/o/{slug_b}/mail/account")).json()
        assert other["state"] == "connected_elsewhere" and other["linked_here"] is False
        assert await _links(owner_conn, org_b) == 0
        before = await _stored(owner_conn, world["user"])
        linked = await client.post(f"/api/o/{slug_b}/mail/links")
        assert linked.status_code == 200 and linked.json()["state"] == "connected"
        after = await _stored(owner_conn, world["user"])
        assert after["credentials"] == before["credentials"]  # no new tokens

    stored = await _stored(owner_conn, world["user"])
    assert [a["status"] for a in stored["accounts"]] == ["active"]
    assert len(stored["credentials"]) == 1 and "fiktiv-access" not in stored["credentials"][0]
    assert await _links(owner_conn, org_a) == 1 and await _links(owner_conn, org_b) == 1
    for org, action in ((org_a, "mail_account.connected"), (org_b, "mail_account.linked")):
        async with in_context(owner_conn, org_id=org):
            cur = await owner_conn.execute(
                "select actor_user_id, metadata from audit_log where organization_id = %s"
                " and action = %s",
                (org, action),
            )
            [row] = await cur.fetchall()
        assert row["actor_user_id"] == world["user"]
        assert row["metadata"]["email_address"] == "oid-123@example.com"


@pytest.mark.parametrize(
    ("headers", "allowed"),
    [
        ({"Sec-Fetch-Site": "cross-site"}, False),
        ({"Sec-Fetch-Site": "same-site"}, False),
        ({"Referer": "https://angripare.example/lockbete"}, False),
        ({}, False),
        ({"Sec-Fetch-Site": "same-origin"}, True),
        ({"Sec-Fetch-Site": "none"}, True),
    ],
)
async def test_only_our_own_pages_can_start_connecting(
    make_app: Callable[..., Any],
    world: dict[str, Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
    headers: dict[str, str],
    allowed: bool,
) -> None:
    """A GET, so the CSRF middleware never sees it: a link on another site must not start a
    flow that ends with the victim's mailbox linked into an organization of its choosing."""
    org_a, slug_a = world["a"]
    async with (
        make_app(microsoft()) as app,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test", headers=headers
        ) as client,
    ):
        await sign_in(app_conn, client, world["user"])
        response = await client.get(f"/api/o/{slug_a}/mail/microsoft/connect")
        if allowed:
            assert response.status_code == 302
            assert "crm_oauth" in response.headers.get("set-cookie", "")
        else:
            assert response.status_code == 403
            assert response.json()["error"]["code"] == "csrf_failed"
            assert "set-cookie" not in response.headers
    assert await _links(owner_conn, org_a) == 0


@pytest.mark.parametrize("problem", ["tampered", "reused", "expired", "other_user"])
async def test_bad_states_store_nothing(
    make_app: Callable[..., Any],
    world: dict[str, Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
    problem: str,
) -> None:
    slug = world["a"][1]
    async with make_app(microsoft()) as app, _client(app) as client:
        await sign_in(app_conn, client, world["user"])
        state = await _start(client, slug)
        if problem == "tampered":
            state = state[:-3] + ("AAA" if not state.endswith("AAA") else "BBB")
            location = await _callback(client, state)
        elif problem == "reused":
            await _callback(client, state)  # the first use connects
            async with in_context(owner_conn, user_id=world["user"]):
                await owner_conn.execute(
                    "delete from mail_account_credentials where user_id = %s", (world["user"],)
                )
            location = await _callback(client, state)
            assert location == "/?mail_error=state_invalid"
            return
        elif problem == "expired":
            with clock.freeze(clock.now() + timedelta(minutes=11)):
                location = await _callback(client, state)
        else:
            stranger = await create_user(owner_conn)
            await add_member(owner_conn, world["a"][0], stranger)
            await sign_in(app_conn, client, stranger)
            location = await _callback(client, state)
    assert "mail_error=" in location and "connected" not in location.split("=")[-1][:9]
    assert (await _stored(owner_conn, world["user"]))["accounts"] == []


@pytest.mark.parametrize(
    ("transport", "code"),
    [
        (microsoft(scope=GRANTED + " " + SEND_SCOPE), "send_scope"),
        (microsoft(inbox_status=404), "no_mailbox"),
    ],
)
async def test_send_scopes_and_missing_mailboxes_store_nothing(
    make_app: Callable[..., Any],
    world: dict[str, Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
    transport: httpx.MockTransport,
    code: str,
) -> None:
    slug = world["a"][1]
    async with make_app(transport) as app, _client(app) as client:
        await sign_in(app_conn, client, world["user"])
        location = await _callback(client, await _start(client, slug))
    assert location == f"/o/{slug}/settings/email?mail_error={code}"
    stored = await _stored(owner_conn, world["user"])
    assert stored == {"accounts": [], "credentials": []}


async def test_a_member_who_left_before_the_callback_stores_nothing(
    make_app: Callable[..., Any],
    world: dict[str, Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
) -> None:
    org, slug = world["a"]
    async with make_app(microsoft()) as app, _client(app) as client:
        await sign_in(app_conn, client, world["user"])
        state = await _start(client, slug)
        async with in_context(owner_conn, org_id=org):
            await owner_conn.execute(
                "update memberships set status = 'deactivated' where organization_id = %s"
                " and user_id = %s",
                (org, world["user"]),
            )
        location = await _callback(client, state)
    assert location.endswith("mail_error=not_member")
    assert (await _stored(owner_conn, world["user"]))["accounts"] == []


async def test_microsoft_errors_go_back_with_a_reason(
    make_app: Callable[..., Any],
    world: dict[str, Any],
    app_conn: AppConnection,
) -> None:
    slug = world["a"][1]
    async with make_app(microsoft()) as app, _client(app) as client:
        await sign_in(app_conn, client, world["user"])
        state = await _start(client, slug)
        response = await client.get(
            "/api/mail/microsoft/callback", params={"state": state, "error": "access_denied"}
        )
    assert response.headers["location"] == f"/o/{slug}/settings/email?mail_error=cancelled"


async def test_a_different_mailbox_needs_confirmation_then_replaces(
    make_app: Callable[..., Any],
    world: dict[str, Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
) -> None:
    slug = world["a"][1]
    async with make_app(microsoft(oid="oid-first")) as app, _client(app) as client:
        await sign_in(app_conn, client, world["user"])
        await _callback(client, await _start(client, slug))
    async with make_app(microsoft(oid="oid-second")) as app, _client(app) as client:
        await sign_in(app_conn, client, world["user"])
        location = await _callback(client, await _start(client, slug))
        assert location.endswith("mail_error=replace_required")
        location = await _callback(client, await _start(client, slug, replace="1"))
        assert location.endswith("mail=connected")
    stored = await _stored(owner_conn, world["user"])
    assert [a["email_address"] for a in stored["accounts"]] == ["oid-second@example.com"]
    assert len(stored["credentials"]) == 1


async def test_connecting_the_calendar_asks_for_read_only_calendar_access(
    make_app: Callable[..., Any],
    world: dict[str, Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
) -> None:
    """ "Anslut kalender" (#127): the request adds the read-only calendar scope; with the
    grant the calendar is on in this organization only, without it nothing changes."""
    (org_a, slug_a), (org_b, _slug_b) = world["a"], world["b"]
    oid = f"oid-kalender-{uuid.uuid4().hex[:8]}"
    async with make_app(microsoft(oid=oid)) as app, _client(app) as client:
        await sign_in(app_conn, client, world["user"])
        assert (await _callback(client, await _start(client, slug_a))).endswith("mail=connected")
        response = await client.get(
            f"/api/o/{slug_a}/mail/microsoft/connect", params={"calendar": "1"}
        )
        scopes = parse_qs(urlsplit(response.headers["location"]).query)["scope"][0].split()
        assert CALENDAR_SCOPE in scopes and set(MICROSOFT_MAIL_SCOPES) <= set(scopes)
        state = parse_qs(urlsplit(response.headers["location"]).query)["state"][0]
        location = await _callback(client, state)
        assert location.endswith("?calendar_error=scope_missing")
        card = (await client.get(f"/api/o/{slug_a}/mail/account")).json()
        assert card["calendar"]["enabled"] is False
    async with (
        make_app(microsoft(scope=f"{GRANTED} {CALENDAR_SCOPE}", oid=oid)) as app,
        _client(app) as client,
    ):
        await sign_in(app_conn, client, world["user"])
        location = await _callback(client, await _start(client, slug_a, calendar="1"))
        assert location == f"/o/{slug_a}/settings/email?calendar=connected"
        card = (await client.get(f"/api/o/{slug_a}/mail/account")).json()
        assert card["calendar"]["consented"] and card["calendar"]["enabled"]
        assert card["calendar"]["share"] == "subject"
    for org, enabled in ((org_a, True), (org_b, False)):
        async with in_context(owner_conn, org_id=org):
            cur = await owner_conn.execute(
                "select bool_or(calendar_enabled) as on from mail_account_org_links"
                " where organization_id = %s",
                (org,),
            )
            row = await cur.fetchone()
        assert bool(row and row["on"]) is enabled
    async with in_context(owner_conn, org_id=org_a):
        cur = await owner_conn.execute(
            "select count(*) as n from audit_log where organization_id = %s"
            " and action = 'calendar.connected'",
            (org_a,),
        )
        assert (await cur.fetchone())["n"] == 1
