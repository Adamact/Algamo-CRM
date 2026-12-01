"""Extra Outlook folders to sync (#83), against Postgres with the fake provider: the
folder tree (Inbox and Sent Items locked, Deleted Items and Junk hidden), saving a
selection (cursor, history, limit of 10), syncing a selected folder, a moved message
staying one message, a deleted folder being dropped with a notice, and stored messages
still reaching only linked organizations."""

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI

from crm.core.config import Settings, get_settings
from crm.core.db import Database
from crm.mail import registry
from crm.mail.fake_provider import FakeMailProvider
from crm.mail.ingest.ingestor import MailMessageIngestor
from crm.mail.provider import Address, MailboxProfile, ProviderMessage, ProviderTokenSet
from crm.mail.repo import accounts, credentials, links
from crm.mail.scopes import MICROSOFT_MAIL_SCOPES
from crm.mail.sync.engine import sync_mailbox
from crm.main import create_app
from crm.security.csrf import CSRF_HEADER
from crm.security.keyring import keyring_from_settings

from .conftest import AppConnection, HarnessDatabase
from .tenancy import add_member, create_org, create_user, in_context, sign_in

pytestmark = pytest.mark.integration

KUNDER = "fake-folder-kunder"
BERTIL = "bertil.bok@exempel-grossisten.example"


@pytest.fixture
def settings(test_database: HarnessDatabase, monkeypatch: pytest.MonkeyPatch) -> Settings:
    monkeypatch.setenv("DATABASE_URL", test_database.app_url)
    monkeypatch.setenv("TOKEN_ENCRYPTION_KEYS", Fernet.generate_key().decode())
    monkeypatch.setenv("MAIL_PROVIDER_MODE", "fake")
    get_settings.cache_clear()
    return get_settings()


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeMailProvider:
    provider = FakeMailProvider([])
    monkeypatch.setattr(registry, "_fake", provider)
    return provider


@pytest.fixture
async def db(test_database: HarnessDatabase) -> AsyncIterator[Database]:
    database = Database(test_database.app_url, max_size=4)
    await database.open()
    try:
        yield database
    finally:
        await database.close()


@asynccontextmanager
async def client_for(app_conn: AppConnection, user: uuid.UUID) -> AsyncIterator[httpx.AsyncClient]:
    application: FastAPI = create_app()
    async with application.router.lifespan_context(application):
        client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=application),
            base_url="http://test",
            headers={**CSRF_HEADER, "Origin": application.state.settings.app_base_url},
        )
        async with client:
            await sign_in(app_conn, client, user)
            yield client


@pytest.fixture
async def world(
    owner_conn: AppConnection, app_conn: AppConnection, settings: Settings
) -> dict[str, Any]:
    tag = uuid.uuid4().hex[:6]
    org_a = await create_org(owner_conn, "Mappar A AB", f"ma-{tag}")
    org_b = await create_org(owner_conn, "Mappar B AB", f"mb-{tag}")
    anna, bo = await create_user(owner_conn), await create_user(owner_conn)
    for org in (org_a, org_b):
        await add_member(owner_conn, org, anna)
        await add_member(owner_conn, org, bo)
    address = f"anna.{tag}@example.com"
    async with in_context(app_conn, user_id=anna):
        account = await accounts.connect_account(
            app_conn,
            anna,
            "microsoft",
            MailboxProfile(provider_account_id=uuid.uuid4().hex, email_address=address),
            MICROSOFT_MAIL_SCOPES,
        )
        await credentials.store_tokens(
            app_conn,
            keyring_from_settings(settings),
            anna,
            account["id"],
            ProviderTokenSet(
                access_token="fiktiv-access",  # noqa: S106 - fictional
                refresh_token="fiktiv-refresh",  # noqa: S106 - fictional
                expires_at=datetime.now(UTC) + timedelta(hours=1),
                granted_scopes=MICROSOFT_MAIL_SCOPES,
            ),
        )
    async with in_context(app_conn, org_id=org_a, user_id=anna):
        await links.create_link(app_conn, org_a, anna, account["id"])
    async with in_context(owner_conn, org_id=org_a):
        cur = await owner_conn.execute(
            "insert into people (organization_id, first_name, outreach_status)"
            " values (%s, 'Bertil', 'not_contacted') returning id",
            (org_a,),
        )
        person = (await cur.fetchone())["id"]
        await owner_conn.execute(
            "insert into person_emails (organization_id, person_id, email, is_primary)"
            " values (%s, %s, %s, true)",
            (org_a, person, BERTIL),
        )
    return {
        "a": org_a,
        "b": org_b,
        "slug": f"ma-{tag}",
        "anna": anna,
        "bo": bo,
        "address": address,
        "account": account["id"],
    }


def msg(n: str, folder: str, to: str) -> ProviderMessage:
    when = datetime.now(UTC) - timedelta(days=1)
    return ProviderMessage(
        provider_message_id=f"pm-{n}",
        internet_message_id=f"<{n}@exempel.example>",
        conversation_id=f"conv-{n}",
        is_draft=False,
        folder_id=folder,
        subject=f"Svar {n}",
        body_preview="",
        from_=Address(BERTIL),
        to=(Address(to),),
        received_at=when,
        sent_at=when,
    )


async def _count(conn: AppConnection, org: uuid.UUID, table: str) -> int:
    async with in_context(conn, org_id=org):
        cur = await conn.execute(
            f"select count(*) as n from {table} where organization_id = %s",  # noqa: S608
            (org,),
        )
        return (await cur.fetchone())["n"]


async def _sync(db: Database, settings: Settings, fake: FakeMailProvider, world: dict) -> Any:
    return await sync_mailbox(
        db, settings, fake, MailMessageIngestor(db), world["account"], world["anna"]
    )


async def test_the_tree_hides_trash_and_locks_inbox_and_sent(
    fake: FakeMailProvider, world: dict[str, Any], app_conn: AppConnection
) -> None:
    async with client_for(app_conn, world["anna"]) as client:
        response = await client.get(f"/api/o/{world['slug']}/mail/folders")
    assert response.status_code == 200, response.text
    body = response.json()
    by_name = {f["name"]: f for f in body["folders"]}
    assert set(by_name) == {"Inkorgen", "Kunder", "Sponsorer", "Skickat"}
    assert by_name["Inkorgen"]["locked"] and by_name["Inkorgen"]["selected"]
    assert by_name["Skickat"]["locked"] and by_name["Skickat"]["selected"]
    assert not by_name["Kunder"]["selected"] and by_name["Kunder"]["parent_id"] == "inbox"
    assert body["max_extra"] == 10 and body["missing"] == []


async def test_selecting_a_folder_syncs_it_and_records_history(
    db: Database,
    settings: Settings,
    fake: FakeMailProvider,
    world: dict[str, Any],
    app_conn: AppConnection,
) -> None:
    async with client_for(app_conn, world["anna"]) as client:
        saved = await client.put(
            f"/api/o/{world['slug']}/mail/folders", json={"folder_ids": [KUNDER, "inbox"]}
        )
        empty = await client.put(f"/api/o/{world['slug']}/mail/folders", json={"folder_ids": []})
        again = await client.put(
            f"/api/o/{world['slug']}/mail/folders", json={"folder_ids": [KUNDER]}
        )
    assert saved.status_code == 200, saved.text
    selected = {f["id"] for f in saved.json()["folders"] if f["selected"]}
    assert selected == {"inbox", "sentitems", KUNDER}
    # Inbox and Sent Items stay on even with an empty selection.
    assert {f["id"] for f in empty.json()["folders"] if f["selected"]} == {"inbox", "sentitems"}
    assert again.status_code == 200

    async with in_context(app_conn, user_id=world["anna"]):
        cur = await app_conn.execute(
            "select folder_id from mail_sync_cursors where mail_account_id = %s",
            (world["account"],),
        )
        assert KUNDER in {r["folder_id"] for r in await cur.fetchall()}
    async with in_context(app_conn, org_id=world["a"]):
        cur = await app_conn.execute(
            "select actor_type, actor_user_id from record_events where entity_id = %s"
            " and field = 'extra_folders' order by occurred_at",
            (world["account"],),
        )
        events = await cur.fetchall()
    assert len(events) == 3
    assert all((e["actor_type"], e["actor_user_id"]) == ("user", world["anna"]) for e in events)

    fake.add_message(msg("k1", KUNDER, world["address"]))
    outcome = await _sync(db, settings, fake, world)
    assert outcome.folders[KUNDER] == "done"
    assert await _count(app_conn, world["a"], "email_messages") == 1
    assert await _count(app_conn, world["b"], "email_messages") == 0  # B is not linked


async def test_a_moved_message_stays_one_message(
    db: Database,
    settings: Settings,
    fake: FakeMailProvider,
    world: dict[str, Any],
    app_conn: AppConnection,
) -> None:
    async with client_for(app_conn, world["anna"]) as client:
        await client.put(f"/api/o/{world['slug']}/mail/folders", json={"folder_ids": [KUNDER]})
    first = msg("mv1", "inbox", world["address"])
    fake.add_message(first)
    await _sync(db, settings, fake, world)
    async with in_context(app_conn, user_id=world["anna"]):
        await app_conn.execute(
            "update mail_accounts set sync_locked_until = null where id = %s", (world["account"],)
        )
    fake.add_message(replace(first, folder_id=KUNDER))  # moved by a rule; same immutable id
    await _sync(db, settings, fake, world)
    assert await _count(app_conn, world["a"], "email_messages") == 1
    assert await _count(app_conn, world["a"], "email_message_sources") == 1


async def test_the_limit_and_unknown_folders_are_enforced(
    fake: FakeMailProvider,
    world: dict[str, Any],
    app_conn: AppConnection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from crm.mail import folders as folders_module
    from crm.mail.provider import MailFolder

    many = [MailFolder(f"fake-extra-{n}", f"Mapp {n}") for n in range(11)]
    original = fake.list_folders

    async def with_many(ctx):
        return [*await original(ctx), *many]

    monkeypatch.setattr(fake, "list_folders", with_many)
    async with client_for(app_conn, world["anna"]) as client:
        base = f"/api/o/{world['slug']}/mail/folders"
        too_many = await client.put(base, json={"folder_ids": [f.id for f in many]})
        ten = await client.put(base, json={"folder_ids": [f.id for f in many[:10]]})
        unknown = await client.put(base, json={"folder_ids": ["deleteditems"]})
    assert too_many.status_code == 422 and too_many.json()["error"]["code"] == "too_many_folders"
    assert ten.status_code == 200
    assert unknown.status_code == 422 and unknown.json()["error"]["code"] == "unknown_folder"
    assert folders_module.MAX_EXTRA_FOLDERS == 10


async def test_a_deleted_folder_is_dropped_with_a_notice(
    db: Database,
    settings: Settings,
    fake: FakeMailProvider,
    world: dict[str, Any],
    app_conn: AppConnection,
) -> None:
    async with client_for(app_conn, world["anna"]) as client:
        await client.put(f"/api/o/{world['slug']}/mail/folders", json={"folder_ids": [KUNDER]})
    fake.delete_folder(KUNDER)
    outcome = await _sync(db, settings, fake, world)
    assert outcome.folders[KUNDER] == "missing" and outcome.status == "synced"
    async with in_context(app_conn, user_id=world["anna"]):
        cur = await app_conn.execute(
            "select folder_id from mail_sync_cursors where mail_account_id = %s",
            (world["account"],),
        )
        assert KUNDER not in {r["folder_id"] for r in await cur.fetchall()}
    async with client_for(app_conn, world["anna"]) as client:
        body = (await client.get(f"/api/o/{world['slug']}/mail/folders")).json()
    assert body["missing"] == ["Kunder"]


async def test_another_user_has_no_folder_selection_here(
    fake: FakeMailProvider, world: dict[str, Any], app_conn: AppConnection
) -> None:
    async with client_for(app_conn, world["bo"]) as client:
        listed = await client.get(f"/api/o/{world['slug']}/mail/folders")
        saved = await client.put(
            f"/api/o/{world['slug']}/mail/folders", json={"folder_ids": [KUNDER]}
        )
    # Bo has no mailbox: an empty tree (never Anna's folders), and saving is refused.
    assert listed.status_code == 200, listed.text
    assert listed.json()["folders"] == [] and listed.json()["missing"] == []
    assert saved.status_code == 409 and saved.json()["error"]["code"] == "mailbox_not_active"
    async with in_context(app_conn, user_id=world["anna"]):
        cur = await app_conn.execute(
            "select extra_folders from mail_accounts where id = %s", (world["account"],)
        )
        assert (await cur.fetchone())["extra_folders"] == []
