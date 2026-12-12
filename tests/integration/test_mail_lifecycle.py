"""The mailbox lifecycle against Postgres (#70): single-flight token refresh, the reasons
that need a new sign-in, "Sluta använda i {organisation}", "Koppla från Outlook" and
member offboarding, with their audit and history entries and the isolation rules."""

import asyncio
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI
from pydantic import SecretStr

from crm.core.config import Settings, get_settings
from crm.core.db import Database
from crm.core.errors import ApiError
from crm.mail import tokens as token_module
from crm.mail.graph.provider import MailConnectError
from crm.mail.provider import MailboxProfile, ProviderTokenSet
from crm.mail.repo import accounts, credentials, links
from crm.mail.scopes import MICROSOFT_MAIL_SCOPES
from crm.main import create_app
from crm.security.csrf import CSRF_HEADER
from crm.security.keyring import keyring_from_settings

from .conftest import AppConnection, HarnessDatabase
from .tenancy import add_member, create_org, create_user, in_context, sign_in

pytestmark = pytest.mark.integration


@pytest.fixture
def settings(test_database: HarnessDatabase, monkeypatch: pytest.MonkeyPatch) -> Settings:
    monkeypatch.setenv("DATABASE_URL", test_database.app_url)
    monkeypatch.setenv("TOKEN_ENCRYPTION_KEYS", Fernet.generate_key().decode())
    get_settings.cache_clear()
    return get_settings()


@pytest.fixture
async def db(test_database: HarnessDatabase) -> AsyncIterator[Database]:
    database = Database(test_database.app_url, max_size=4)
    await database.open()
    try:
        yield database
    finally:
        await database.close()


@pytest.fixture
def make_app(settings: Settings) -> Callable[..., Any]:
    @asynccontextmanager
    async def factory() -> AsyncIterator[FastAPI]:
        application = create_app()
        async with application.router.lifespan_context(application):
            yield application

    return factory


def _client(app: FastAPI) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
        headers={**CSRF_HEADER, "Origin": app.state.settings.app_base_url},
    )


def _tokens(label: str, expires_in: timedelta = timedelta(hours=1)) -> ProviderTokenSet:
    return ProviderTokenSet(
        access_token=f"fiktiv-access-{label}",
        refresh_token=f"fiktiv-refresh-{label}",
        expires_at=datetime.now(UTC) + expires_in,
        granted_scopes=MICROSOFT_MAIL_SCOPES,
    )


async def _seed(
    conn: AppConnection,
    settings: Settings,
    user: uuid.UUID,
    orgs: list[uuid.UUID],
    expires_in: timedelta = timedelta(hours=1),
) -> dict[str, Any]:
    """A connected mailbox with tokens, linked to `orgs`."""
    oid = uuid.uuid4().hex
    profile = MailboxProfile(
        provider_account_id=oid,
        email_address=f"{oid[:8]}@example.com",
        display_name="Anna Berg",
        provider_tenant_id=None,
    )
    async with in_context(conn, user_id=user):
        account = await accounts.connect_account(
            conn, user, "microsoft", profile, MICROSOFT_MAIL_SCOPES
        )
        await credentials.store_tokens(
            conn,
            keyring_from_settings(settings),
            user,
            account["id"],
            _tokens("gammal", expires_in),
        )
    link_ids = {}
    for org in orgs:
        async with in_context(conn, org_id=org, user_id=user):
            link_ids[org] = (await links.create_link(conn, org, user, account["id"]))["id"]
    return {"account": account, "links": link_ids}


@pytest.fixture
async def world(owner_conn: AppConnection) -> dict[str, Any]:
    slug_a, slug_b = f"a-{uuid.uuid4().hex[:8]}", f"b-{uuid.uuid4().hex[:8]}"
    org_a = await create_org(owner_conn, "Post A AB", slug_a)
    org_b = await create_org(owner_conn, "Post B AB", slug_b)
    user, other, admin = [await create_user(owner_conn) for _ in range(3)]
    for org in (org_a, org_b):
        await add_member(owner_conn, org, user)
        await add_member(owner_conn, org, other)
        await add_member(owner_conn, org, admin, role="admin")
    return {
        "user": user,
        "other": other,
        "admin": admin,
        "a": (org_a, slug_a),
        "b": (org_b, slug_b),
    }


class CountingProvider:
    """Microsoft's token endpoint: counts the calls and answers after a short pause, so
    two concurrent refreshes overlap."""

    def __init__(self, error: str | None = None, scopes: tuple[str, ...] | None = None) -> None:
        self.calls = 0
        self.error = error
        self.scopes = scopes

    async def refresh(self, refresh_token: str) -> ProviderTokenSet:
        self.calls += 1
        assert refresh_token == _tokens("gammal").refresh_token
        await asyncio.sleep(0.2)
        if self.error:
            raise MailConnectError(self.error)
        tokens = _tokens("ny")
        if self.scopes is not None:
            return ProviderTokenSet(
                tokens.access_token, tokens.refresh_token, tokens.expires_at, self.scopes
            )
        return tokens


async def _account_row(conn: AppConnection, user: uuid.UUID) -> dict[str, Any]:
    async with in_context(conn, user_id=user):
        cur = await conn.execute(
            "select id, status, status_reason, auth_failed_at, deleted_at from mail_accounts"
            " where user_id = %s order by created_at desc limit 1",
            (user,),
        )
        row = await cur.fetchone()
    assert row is not None
    return row


async def _credential_count(conn: AppConnection, user: uuid.UUID) -> int:
    async with in_context(conn, user_id=user):
        cur = await conn.execute(
            "select count(*) as n from mail_account_credentials where user_id = %s", (user,)
        )
        return (await cur.fetchone())["n"]


async def _live_links(conn: AppConnection, org: uuid.UUID) -> list[uuid.UUID]:
    async with in_context(conn, org_id=org):
        cur = await conn.execute(
            "select id from mail_account_org_links where organization_id = %s"
            " and deleted_at is null",
            (org,),
        )
        return [r["id"] for r in await cur.fetchall()]


async def _audit(conn: AppConnection, org: uuid.UUID, action: str) -> list[dict[str, Any]]:
    async with in_context(conn, org_id=org):
        cur = await conn.execute(
            "select actor_user_id, metadata from audit_log where organization_id = %s"
            " and action = %s",
            (org, action),
        )
        return await cur.fetchall()


# --- token refresh ------------------------------------------------------------------------


async def test_a_fresh_token_is_returned_without_a_request(
    db: Database, settings: Settings, world: dict[str, Any], app_conn: AppConnection
) -> None:
    seeded = await _seed(app_conn, settings, world["user"], [world["a"][0]])
    provider = CountingProvider()
    token = await token_module.get_valid_access_token(
        db, settings, provider, world["user"], seeded["account"]["id"]
    )
    assert token == _tokens("gammal").access_token and provider.calls == 0


async def test_two_concurrent_refreshes_make_one_request(
    db: Database, settings: Settings, world: dict[str, Any], app_conn: AppConnection
) -> None:
    seeded = await _seed(
        app_conn, settings, world["user"], [world["a"][0]], expires_in=timedelta(minutes=2)
    )
    provider = CountingProvider()
    account_id = seeded["account"]["id"]
    first, second = await asyncio.gather(
        token_module.get_valid_access_token(db, settings, provider, world["user"], account_id),
        token_module.get_valid_access_token(db, settings, provider, world["user"], account_id),
    )
    assert provider.calls == 1
    assert first == second == _tokens("ny").access_token
    async with in_context(app_conn, user_id=world["user"]):
        stored = await credentials.read_tokens(
            app_conn, keyring_from_settings(settings), world["user"], account_id
        )
    assert stored.refresh_token == _tokens("ny").refresh_token  # the rotated one replaced the old


async def test_invalid_grant_needs_reauth_with_history_and_a_banner_for_the_owner_only(
    db: Database,
    settings: Settings,
    world: dict[str, Any],
    app_conn: AppConnection,
    make_app: Callable[..., Any],
) -> None:
    org_a, slug_a = world["a"]
    seeded = await _seed(
        app_conn, settings, world["user"], [org_a], expires_in=timedelta(seconds=-5)
    )
    provider = CountingProvider(error="invalid_grant")
    with pytest.raises(token_module.MailReauthRequired) as raised:
        await token_module.get_valid_access_token(
            db, settings, provider, world["user"], seeded["account"]["id"]
        )
    assert raised.value.reason == "invalid_grant"
    row = await _account_row(app_conn, world["user"])
    assert row["status"] == "needs_reauth" and row["status_reason"] == "invalid_grant"
    assert row["auth_failed_at"] is not None
    assert await _credential_count(app_conn, world["user"]) == 1  # nothing deleted
    async with in_context(app_conn, org_id=org_a):
        cur = await app_conn.execute(
            "select actor_type, source, old_value, new_value from record_events"
            " where organization_id = %s and entity_type = 'mail_account' and field = 'status'",
            (org_a,),
        )
        [event] = await cur.fetchall()
    assert (event["actor_type"], event["source"]) == ("system", "email-sync")
    assert (event["old_value"], event["new_value"]) == ("active", "needs_reauth")

    # Sync stops: a later call does not even ask Microsoft.
    with pytest.raises(token_module.MailReauthRequired):
        await token_module.get_valid_access_token(
            db, settings, provider, world["user"], seeded["account"]["id"]
        )
    assert provider.calls == 1

    async with make_app() as app, _client(app) as client:
        await sign_in(app_conn, client, world["user"])
        owner_card = (await client.get(f"/api/o/{slug_a}/mail/account")).json()
        await sign_in(app_conn, client, world["other"])
        other_card = (await client.get(f"/api/o/{slug_a}/mail/account")).json()
    assert owner_card["needs_reauth"] is True and owner_card["state"] == "needs_reauth"
    assert other_card["needs_reauth"] is False and other_card["state"] == "not_connected"


async def test_a_mailbox_without_stored_tokens_needs_reauth_not_a_404(
    db: Database, settings: Settings, world: dict[str, Any], app_conn: AppConnection
) -> None:
    """A seeded demo mailbox, or a restore without the credentials table: the draft used
    to stay pending behind a 404 and the sync job crashed on every tick."""
    org_a, _ = world["a"]
    seeded = await _seed(app_conn, settings, world["user"], [org_a])
    async with in_context(app_conn, user_id=world["user"]):
        assert await credentials.delete_tokens(app_conn, world["user"], seeded["account"]["id"])
    provider = CountingProvider()
    with pytest.raises(token_module.MailReauthRequired) as raised:
        await token_module.get_valid_access_token(
            db, settings, provider, world["user"], seeded["account"]["id"]
        )
    assert raised.value.reason == "credentials_missing"
    row = await _account_row(app_conn, world["user"])
    assert row["status"] == "needs_reauth" and row["status_reason"] == "credentials_missing"
    assert row["auth_failed_at"] is not None
    assert provider.calls == 0

    # Someone else's mailbox is still not found, and stays as it was.
    other = await _seed(app_conn, settings, world["other"], [org_a])
    with pytest.raises(ApiError) as denied:
        await token_module.get_valid_access_token(
            db, settings, provider, world["user"], other["account"]["id"]
        )
    assert denied.value.status == 404
    assert (await _account_row(app_conn, world["other"]))["status"] == "active"


async def test_a_send_scope_in_the_refresh_stores_nothing(
    db: Database, settings: Settings, world: dict[str, Any], app_conn: AppConnection
) -> None:
    seeded = await _seed(
        app_conn, settings, world["user"], [world["a"][0]], expires_in=timedelta(seconds=-5)
    )
    provider = CountingProvider(error="send_scope")
    with pytest.raises(token_module.MailReauthRequired) as raised:
        await token_module.get_valid_access_token(
            db, settings, provider, world["user"], seeded["account"]["id"]
        )
    assert raised.value.reason == "forbidden_scope"
    row = await _account_row(app_conn, world["user"])
    assert (row["status"], row["status_reason"]) == ("needs_reauth", "forbidden_scope")
    async with in_context(app_conn, user_id=world["user"]):
        stored = await credentials.read_tokens(
            app_conn, keyring_from_settings(settings), world["user"], seeded["account"]["id"]
        )
    assert stored.refresh_token == _tokens("gammal").refresh_token


async def test_transient_failures_retry_and_leave_the_status(
    db: Database,
    settings: Settings,
    world: dict[str, Any],
    app_conn: AppConnection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(token_module, "BACKOFF_SECONDS", (0.0, 0.0))
    seeded = await _seed(
        app_conn, settings, world["user"], [world["a"][0]], expires_in=timedelta(seconds=-5)
    )
    provider = CountingProvider(error="transient")
    with pytest.raises(token_module.MailTokenUnavailable):
        await token_module.get_valid_access_token(
            db, settings, provider, world["user"], seeded["account"]["id"]
        )
    assert provider.calls == 3
    assert (await _account_row(app_conn, world["user"]))["status"] == "active"


@pytest.mark.parametrize("keys", ["", "other"])
async def test_a_missing_or_rotated_key_is_unavailable_not_a_crash(
    db: Database,
    settings: Settings,
    world: dict[str, Any],
    app_conn: AppConnection,
    keys: str,
) -> None:
    """No TOKEN_ENCRYPTION_KEYS, or only a key the tokens were not sealed with: the server's
    problem. Unavailable (503 / the sync run stops), the mailbox stays active."""
    seeded = await _seed(app_conn, settings, world["user"], [world["a"][0]])
    broken = settings.model_copy(
        update={
            "token_encryption_keys": SecretStr(Fernet.generate_key().decode())
            if keys == "other"
            else None
        }
    )
    provider = CountingProvider()
    with pytest.raises(token_module.MailTokenUnavailable):
        await token_module.get_valid_access_token(
            db, broken, provider, world["user"], seeded["account"]["id"]
        )
    assert provider.calls == 0
    assert (await _account_row(app_conn, world["user"]))["status"] == "active"


# --- unlink, disconnect, offboarding ------------------------------------------------------


async def test_unlinking_in_one_org_keeps_the_other_and_the_tokens(
    settings: Settings,
    world: dict[str, Any],
    app_conn: AppConnection,
    make_app: Callable[..., Any],
) -> None:
    (org_a, slug_a), (org_b, _) = world["a"], world["b"]
    seeded = await _seed(app_conn, settings, world["user"], [org_a, org_b])
    async with make_app() as app, _client(app) as client:
        await sign_in(app_conn, client, world["user"])
        card = (await client.get(f"/api/o/{slug_a}/mail/account")).json()
        assert card["link_id"] == str(seeded["links"][org_a])
        response = await client.post(f"/api/o/{slug_a}/mail/links/{card['link_id']}/unlink")
        assert response.status_code == 200, response.text
        assert response.json()["state"] == "connected_elsewhere"
    assert await _live_links(app_conn, org_a) == []
    assert await _live_links(app_conn, org_b) == [seeded["links"][org_b]]
    assert await _credential_count(app_conn, world["user"]) == 1
    [entry] = await _audit(app_conn, org_a, "mail_account.unlinked")
    assert entry["actor_user_id"] == world["user"] and entry["metadata"]["reason"] == "user"
    async with in_context(app_conn, org_id=org_a):
        cur = await app_conn.execute(
            "select new_value from record_events where entity_type = 'mail_account_link'"
            " and entity_id = %s and field = 'status'",
            (seeded["links"][org_a],),
        )
        assert [r["new_value"] for r in await cur.fetchall()] == ["removed"]


async def test_another_user_cannot_unlink_or_disconnect_my_mailbox(
    settings: Settings,
    world: dict[str, Any],
    app_conn: AppConnection,
    make_app: Callable[..., Any],
) -> None:
    org_a, slug_a = world["a"]
    seeded = await _seed(app_conn, settings, world["user"], [org_a])
    for intruder in (world["other"], world["admin"]):
        async with make_app() as app, _client(app) as client:
            await sign_in(app_conn, client, intruder)
            link_id = seeded["links"][org_a]
            unlinked = await client.post(f"/api/o/{slug_a}/mail/links/{link_id}/unlink")
            disconnected = await client.post(f"/api/o/{slug_a}/mail/account/disconnect")
        assert unlinked.status_code == 404
        assert disconnected.status_code == 404
    assert await _live_links(app_conn, org_a) == [seeded["links"][org_a]]
    assert await _credential_count(app_conn, world["user"]) == 1


async def test_a_link_of_another_org_is_not_found_and_stays(
    settings: Settings,
    world: dict[str, Any],
    app_conn: AppConnection,
    make_app: Callable[..., Any],
) -> None:
    (org_a, slug_a), (org_b, _) = world["a"], world["b"]
    seeded = await _seed(app_conn, settings, world["user"], [org_a, org_b])
    async with make_app() as app, _client(app) as client:
        await sign_in(app_conn, client, world["user"])
        response = await client.post(f"/api/o/{slug_a}/mail/links/{seeded['links'][org_b]}/unlink")
    assert response.status_code == 404
    assert await _live_links(app_conn, org_b) == [seeded["links"][org_b]]
    # The app role in org A sees none of org B's links.
    async with in_context(app_conn, org_id=org_a):
        cur = await app_conn.execute("select organization_id from mail_account_org_links")
        assert {r["organization_id"] for r in await cur.fetchall()} <= {org_a}


async def test_disconnect_shreds_the_tokens_removes_every_link_and_audits(
    settings: Settings,
    world: dict[str, Any],
    app_conn: AppConnection,
    make_app: Callable[..., Any],
) -> None:
    (org_a, slug_a), (org_b, _) = world["a"], world["b"]
    seeded = await _seed(app_conn, settings, world["user"], [org_a, org_b])
    async with make_app() as app, _client(app) as client:
        await sign_in(app_conn, client, world["user"])
        response = await client.post(f"/api/o/{slug_a}/mail/account/disconnect")
        assert response.status_code == 200, response.text
        assert response.json()["state"] == "not_connected"
        assert (await client.get(f"/api/o/{slug_a}/mail/account")).json()["state"] == (
            "not_connected"
        )
    assert await _credential_count(app_conn, world["user"]) == 0
    assert await _live_links(app_conn, org_a) == [] and await _live_links(app_conn, org_b) == []
    row = await _account_row(app_conn, world["user"])
    assert row["status"] == "disconnected" and row["deleted_at"] is not None
    for org in (org_a, org_b):
        [entry] = await _audit(app_conn, org, "mail_account.disconnected")
        assert entry["metadata"]["messages_removed"] == 0
        async with in_context(app_conn, org_id=org):
            cur = await app_conn.execute(
                "select new_value from record_events where entity_type = 'mail_account'"
                " and entity_id = %s and field = 'status'",
                (seeded["account"]["id"],),
            )
            assert [r["new_value"] for r in await cur.fetchall()] == ["disconnected"]


async def test_removing_a_member_removes_only_that_orgs_link_then_shreds(
    settings: Settings,
    world: dict[str, Any],
    app_conn: AppConnection,
    make_app: Callable[..., Any],
) -> None:
    (org_a, slug_a), (org_b, slug_b) = world["a"], world["b"]
    seeded = await _seed(app_conn, settings, world["user"], [org_a, org_b])

    async def remove_from(org: uuid.UUID, slug: str) -> None:
        async with in_context(app_conn, org_id=org):
            cur = await app_conn.execute(
                "select id from memberships where organization_id = %s and user_id = %s",
                (org, world["user"]),
            )
            membership = (await cur.fetchone())["id"]
        async with make_app() as app, _client(app) as client:
            await sign_in(app_conn, client, world["admin"])
            response = await client.post(f"/api/o/{slug}/members/{membership}/deactivate")
            assert response.status_code == 200, response.text

    await remove_from(org_a, slug_a)
    assert await _live_links(app_conn, org_a) == []
    assert await _live_links(app_conn, org_b) == [seeded["links"][org_b]]
    assert await _credential_count(app_conn, world["user"]) == 1
    [entry] = await _audit(app_conn, org_a, "mail_account.unlinked")
    assert entry["actor_user_id"] == world["admin"]
    assert entry["metadata"]["reason"] == "member_removed"

    await remove_from(org_b, slug_b)
    assert await _live_links(app_conn, org_b) == []
    assert await _credential_count(app_conn, world["user"]) == 0
    row = await _account_row(app_conn, world["user"])
    assert (row["status"], row["status_reason"]) == ("disconnected", "member_removed")


async def test_the_shred_function_refuses_active_members_and_other_orgs(
    settings: Settings, world: dict[str, Any], app_conn: AppConnection
) -> None:
    org_a, _ = world["a"]
    await _seed(app_conn, settings, world["user"], [])
    with pytest.raises(Exception, match="departed member"):
        async with in_context(app_conn, org_id=org_a, user_id=world["admin"]):
            await app_conn.execute("select crm_mail_offboard_shred(%s)", (world["user"],))
    with pytest.raises(Exception, match="organization in context"):
        async with in_context(app_conn, user_id=world["admin"]):
            await app_conn.execute("select crm_mail_offboard_shred(%s)", (world["user"],))
    assert await _credential_count(app_conn, world["user"]) == 1
