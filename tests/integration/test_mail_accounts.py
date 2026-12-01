"""Mailbox connections (#67) against the real database: user-scoped accounts and
credentials, org-scoped links, encrypted tokens, rotation and history."""

import base64
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import pytest
from cryptography.fernet import Fernet

from crm.core.db import Database
from crm.mail.provider import MailboxProfile, ProviderTokenSet
from crm.mail.repo import accounts, credentials, links
from crm.mail.scopes import MICROSOFT_MAIL_SCOPES
from crm.security.keyring import Keyring, KeyringBindingError, KeyringError
from crm.security.reencrypt import reencrypt_all

from .conftest import AppConnection, HarnessDatabase
from .tenancy import add_member, create_org, create_user, in_context

pytestmark = pytest.mark.integration

KEY_A = Fernet.generate_key().decode()
KEY_B = Fernet.generate_key().decode()
RING = Keyring([KEY_A])


def _profile(oid: str | None = None) -> MailboxProfile:
    oid = oid or f"oid-{uuid.uuid4().hex[:8]}"
    return MailboxProfile(oid, f"{oid}@Example.com", "Fiktiv Person", "tenant-1")


def _tokens(size: int = 40) -> ProviderTokenSet:
    return ProviderTokenSet(
        access_token="fiktiv-access-" + "a" * size,
        refresh_token="fiktiv-refresh-" + "r" * size,
        expires_at=datetime.now(UTC) + timedelta(hours=1),
        granted_scopes=MICROSOFT_MAIL_SCOPES,
    )


async def _connect(conn: AppConnection, user: uuid.UUID, oid: str | None = None) -> dict:
    async with in_context(conn, user_id=user):
        return await accounts.connect_account(
            conn, user, "microsoft", _profile(oid), MICROSOFT_MAIL_SCOPES
        )


@pytest.fixture
async def db(test_database: HarnessDatabase) -> AsyncIterator[Database]:
    database = Database(test_database.app_url, max_size=2)
    await database.open()
    try:
        yield database
    finally:
        await database.close()


async def test_users_see_only_their_own_mailboxes_and_credentials(
    app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    x, y = await create_user(owner_conn), await create_user(owner_conn)
    account_x = await _connect(app_conn, x)
    account_y = await _connect(app_conn, y)
    async with in_context(app_conn, user_id=y):
        await credentials.store_tokens(app_conn, RING, y, account_y["id"], _tokens())
    assert account_x["email_address"].islower()

    async with in_context(app_conn, user_id=x):
        cur = await app_conn.execute("select id from mail_accounts")
        assert [r["id"] for r in await cur.fetchall()] == [account_x["id"]]
        cur = await app_conn.execute("select mail_account_id from mail_account_credentials")
        assert await cur.fetchall() == []
        assert [a["id"] for a in await accounts.list_accounts(app_conn, x)] == [account_x["id"]]
        with pytest.raises(Exception, match="not_found"):
            await credentials.read_tokens(app_conn, RING, x, account_y["id"])


async def test_a_mailbox_can_be_connected_by_one_user_only(
    app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    first, second = await create_user(owner_conn), await create_user(owner_conn)
    oid = f"oid-{uuid.uuid4().hex[:8]}"
    created = await _connect(app_conn, first, oid)
    # The same user reconnecting gets the same mailbox back.
    assert (await _connect(app_conn, first, oid))["id"] == created["id"]
    with pytest.raises(accounts.MailboxConnectedElsewhere) as refused:
        await _connect(app_conn, second, oid)
    assert refused.value.code == "mailbox_connected_elsewhere"


async def test_links_are_scoped_to_the_organization(
    app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    org_a, org_b = await create_org(owner_conn), await create_org(owner_conn)
    member, admin_a = await create_user(owner_conn), await create_user(owner_conn)
    await add_member(owner_conn, org_a, member)
    await add_member(owner_conn, org_b, member)
    await add_member(owner_conn, org_a, admin_a, role="admin")
    account = await _connect(app_conn, member)
    for org in (org_a, org_b):
        async with in_context(app_conn, org_id=org, user_id=member):
            await links.create_link(app_conn, org, member, account["id"])

    # The admin of A sees the member's link in A (address, status), not the one in B.
    async with in_context(app_conn, org_id=org_a, user_id=admin_a):
        listed = await links.list_links(app_conn, org_a)
        assert [(r["user_id"], r["email_address"]) for r in listed] == [
            (member, account["email_address"])
        ]
        assert "access_token_enc" not in listed[0]
        cur = await app_conn.execute("select organization_id from mail_account_org_links")
        assert {r["organization_id"] for r in await cur.fetchall()} == {org_a}
        # Not the admin's mailbox: invisible, and so impossible to link.
        with pytest.raises(Exception, match="not_found"):
            await links.create_link(app_conn, org_a, admin_a, account["id"])


async def test_a_link_needs_an_active_membership(
    app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    org, user = await create_org(owner_conn), await create_user(owner_conn)
    await add_member(owner_conn, org, user, status="deactivated")
    account = await _connect(app_conn, user)
    async with in_context(app_conn, org_id=org, user_id=user):
        with pytest.raises(Exception, match="not_an_active_member"):
            await links.create_link(app_conn, org, user, account["id"])


async def test_credentials_round_trip_and_never_store_plaintext(
    app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    user = await create_user(owner_conn)
    account = await _connect(app_conn, user)
    tokens = _tokens(size=1500)  # longer than 1 kB
    async with in_context(app_conn, user_id=user):
        await credentials.store_tokens(app_conn, RING, user, account["id"], tokens)
        stored = await credentials.read_tokens(app_conn, RING, user, account["id"])
        cur = await app_conn.execute(
            "select row_to_json(c)::text as raw from mail_account_credentials c"
        )
        raw = (await cur.fetchone())["raw"]
    assert stored.access_token == tokens.access_token
    assert stored.refresh_token == tokens.refresh_token
    for secret in (tokens.access_token[:40], tokens.refresh_token[:40]):
        assert secret not in raw
        assert base64.b64encode(secret.encode()).decode()[:30] not in raw
        assert secret.encode().hex()[:30] not in raw
    assert tokens.access_token not in repr(stored)


async def test_a_copied_or_tampered_ciphertext_cannot_be_decrypted(
    app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    user = await create_user(owner_conn)
    first, second = await _connect(app_conn, user), await _connect(app_conn, user)
    tokens = _tokens()
    async with in_context(app_conn, user_id=user):
        await credentials.store_tokens(app_conn, RING, user, first["id"], tokens)
        await credentials.store_tokens(app_conn, RING, user, second["id"], _tokens())
        # Copy the first mailbox's refresh token into the second mailbox's row.
        await app_conn.execute(
            "update mail_account_credentials set refresh_token_enc ="
            " (select refresh_token_enc from mail_account_credentials where mail_account_id = %s)"
            " where mail_account_id = %s",
            (first["id"], second["id"]),
        )
        with pytest.raises(KeyringBindingError):
            await credentials.read_tokens(app_conn, RING, user, second["id"])
        # Copy across columns within one row.
        await app_conn.execute(
            "update mail_account_credentials set access_token_enc = refresh_token_enc"
            " where mail_account_id = %s",
            (first["id"],),
        )
        with pytest.raises(KeyringBindingError):
            await credentials.read_tokens(app_conn, RING, user, first["id"])
        # Flip one character of a stored ciphertext.
        await credentials.store_tokens(app_conn, RING, user, first["id"], tokens)
        cur = await app_conn.execute(
            "select access_token_enc from mail_account_credentials where mail_account_id = %s",
            (first["id"],),
        )
        value = (await cur.fetchone())["access_token_enc"]
        flipped = value[:20] + ("A" if value[20] != "A" else "B") + value[21:]
        await app_conn.execute(
            "update mail_account_credentials set access_token_enc = %s where mail_account_id = %s",
            (flipped, first["id"]),
        )
        with pytest.raises(KeyringError) as error:
            await credentials.read_tokens(app_conn, RING, user, first["id"])
    assert tokens.access_token not in str(error.value) and flipped not in str(error.value)


async def test_key_rotation_reencrypts_the_tokens(
    db: Database, app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    user = await create_user(owner_conn)
    account = await _connect(app_conn, user)
    tokens = _tokens()
    async with in_context(app_conn, user_id=user):
        await credentials.store_tokens(app_conn, RING, user, account["id"], tokens)

    result = await reencrypt_all(db, Keyring([KEY_B, KEY_A]))

    # Other tests in this database leave tampered rows on purpose: they count as failed.
    assert result.columns["mail_account_credentials.access_token_enc"].rotated >= 1
    async with in_context(app_conn, user_id=user):
        stored = await credentials.read_tokens(app_conn, Keyring([KEY_B]), user, account["id"])
    assert stored.access_token == tokens.access_token


async def test_a_background_status_change_is_in_every_linked_orgs_history(
    db: Database, app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    org_a, org_b = await create_org(owner_conn), await create_org(owner_conn)
    user = await create_user(owner_conn)
    for org in (org_a, org_b):
        await add_member(owner_conn, org, user)
    account = await _connect(app_conn, user)
    for org in (org_a, org_b):
        async with in_context(app_conn, org_id=org, user_id=user):
            await links.create_link(app_conn, org, user, account["id"])

    async with accounts.mail_sync_tx(db, user) as conn:
        await accounts.set_status(conn, user, account["id"], "needs_reauth", "invalid_grant")

    for org in (org_a, org_b):
        async with in_context(owner_conn, org_id=org):
            cur = await owner_conn.execute(
                "select field, old_value, new_value, actor_type, actor_user_id, source"
                " from record_events where organization_id = %s and entity_type = 'mail_account'"
                " and entity_id = %s",
                (org, account["id"]),
            )
            rows = await cur.fetchall()
        assert rows == [
            {
                "field": "status",
                "old_value": "active",
                "new_value": "needs_reauth",
                "actor_type": "system",
                "actor_user_id": user,
                "source": "email-sync",
            }
        ]


async def test_link_changes_are_in_the_field_history(
    app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    org, user = await create_org(owner_conn), await create_user(owner_conn)
    await add_member(owner_conn, org, user)
    account = await _connect(app_conn, user)
    async with in_context(app_conn, org_id=org, user_id=user):
        link = await links.create_link(app_conn, org, user, account["id"])
    async with in_context(app_conn, org_id=org, user_id=user):
        await links.set_sync_enabled(app_conn, org, link["id"], False, user)
    async with in_context(owner_conn, org_id=org):
        cur = await owner_conn.execute(
            "select action, field from record_events where organization_id = %s"
            " and entity_type = 'mail_account_link' and entity_id = %s order by occurred_at",
            (org, link["id"]),
        )
        events = [(r["action"], r["field"]) for r in await cur.fetchall()]
    assert ("updated", "sync_enabled") in events and events[0][0] == "created"
