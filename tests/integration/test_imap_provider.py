"""IMAP mailboxes (#126) against Postgres and a real IMAP server (GreenMail, see
tests/integration/greenmail.py): connecting with a connection test, drafts appended to the
Drafts folder, and the headers-only poll feeding send and reply detection. Nothing is ever
sent (R1): the tests play the member's mail program by filing messages in Skickat and the
contact's by delivering to the inbox."""

import logging
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI
from redis.asyncio import Redis

from crm.core.config import Settings, get_settings
from crm.core.db import Database
from crm.mail.imap import lock
from crm.mail.imap.client import ImapAccount
from crm.mail.imap.lock import lock_key
from crm.mail.imap.sync import poll_mailbox
from crm.mail.provider import Address, DraftAttachment, DraftInput
from crm.mail.providers.imap import ImapMailbox, ImapProvider
from crm.main import create_app
from crm.security.csrf import CSRF_HEADER
from crm.worker.jobs.imap_sync import due_mailboxes, imap_sync_tick
from crm.worker.queue import job_arguments

from . import greenmail
from .conftest import AppConnection, HarnessDatabase
from .tenancy import add_member, create_org, create_user, in_context, sign_in

pytestmark = pytest.mark.integration

SUBJECT = "Hej Åsa, välkommen till Örebro!"
BODY = "Hej Åsa,\n\nVälkommen till föreningens höstmöte i Örebro.\n\nHälsningar Saga"


class Locks:
    """The Redis calls the poll makes: its per-mailbox lock."""

    def __init__(self) -> None:
        self.values: dict[str, str] = {}

    async def set(self, key: str, value: str, nx: bool = False, ex: int | None = None) -> bool:
        if nx and key in self.values:
            return False
        self.values[key] = value
        return True

    async def eval(self, _script: str, _keys: int, key: str, token: str) -> int:
        if self.values.get(key) == token:
            del self.values[key]
            return 1
        return 0


@pytest.fixture(scope="module")
def cert(tmp_path_factory: pytest.TempPathFactory) -> Path:
    greenmail.require_greenmail()
    return greenmail.pinned_certificate(tmp_path_factory.mktemp("greenmail"))


@pytest.fixture
def settings(
    test_database: HarnessDatabase, monkeypatch: pytest.MonkeyPatch, cert: Path
) -> Settings:
    monkeypatch.setenv("DATABASE_URL", test_database.app_url)
    monkeypatch.setenv("TOKEN_ENCRYPTION_KEYS", Fernet.generate_key().decode())
    monkeypatch.setenv("GDPR_SUPPRESSION_KEY", "fiktiv-nyckel-" + "x" * 32)
    # GreenMail on 127.0.0.1 with its self-signed certificate (refused in production).
    monkeypatch.setenv("IMAP_ALLOW_PRIVATE_HOSTS", "true")
    monkeypatch.setenv("IMAP_PINNED_CERT_FILE", str(cert))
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


@asynccontextmanager
async def signed_in(
    make_app: Callable[..., Any], app_conn: AppConnection, user: uuid.UUID
) -> AsyncIterator[httpx.AsyncClient]:
    async with make_app() as app:
        client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
            headers={**CSRF_HEADER, "Origin": app.state.settings.app_base_url},
            timeout=60,
        )
        async with client:
            await sign_in(app_conn, client, user)
            yield client


async def _contact(owner: AppConnection, org: uuid.UUID, first: str, address: str) -> uuid.UUID:
    async with in_context(owner, org_id=org):
        cur = await owner.execute(
            "insert into people (organization_id, first_name, last_name, outreach_status)"
            " values (%s, %s, 'Öberg', 'not_contacted') returning id",
            (org, first),
        )
        row = await cur.fetchone()
        assert row is not None
        await owner.execute(
            "insert into person_emails (organization_id, person_id, email, is_primary)"
            " values (%s, %s, %s, true)",
            (org, row["id"], address),
        )
        return row["id"]


@pytest.fixture
async def world(owner_conn: AppConnection, cert: Path) -> dict[str, Any]:
    """Saga is a member of A with a GreenMail mailbox (folders Utkast, Skickat and
    Skräppost); Åsa and Bertil are A's contacts."""
    tag = uuid.uuid4().hex[:8]
    slug = f"imap-{tag}"
    org = await create_org(owner_conn, "IMAP-föreningen", slug)
    saga = await create_user(owner_conn)
    await add_member(owner_conn, org, saga)
    box = greenmail.Mailbox.fresh(cert)
    box.create("Utkast", "Skickat", "Skr&AOQ-ppost")
    asa, bertil = f"asa.oberg.{tag}@example.com", f"bertil.bok.{tag}@example.com"
    return {
        "org": org,
        "slug": slug,
        "saga": saga,
        "box": box,
        "asa": asa,
        "bertil": bertil,
        "contact": await _contact(owner_conn, org, "Åsa", asa),
        "colleague": await _contact(owner_conn, org, "Bertil", bertil),
    }


def _form(box: greenmail.Mailbox, **values: Any) -> dict[str, Any]:
    return {
        "email_address": box.address,
        "host": greenmail.HOST,
        "port": greenmail.PORT,
        "username": box.address,
        "password": box.password,
        **values,
    }


async def _connect(client: httpx.AsyncClient, world: dict[str, Any]) -> dict[str, Any]:
    response = await client.post(f"/api/o/{world['slug']}/mail/imap", json=_form(world["box"]))
    assert response.status_code == 200, response.text
    return response.json()


async def _rows(conn: AppConnection, org: uuid.UUID, query: str, *params: Any) -> list[Any]:
    async with in_context(conn, org_id=org):
        cur = await conn.execute(query.encode(), params)
        return await cur.fetchall()


async def _draft(client: httpx.AsyncClient, world: dict[str, Any], **values: Any) -> Any:
    body = {
        "draft_id": str(uuid.uuid4()),
        "contact_id": str(world["contact"]),
        "to": [world["asa"]],
        "cc": [],
        "subject": SUBJECT,
        "body_text": BODY,
        "open_method": "outlook_web",
        **values,
    }
    response = await client.post(f"/api/o/{world['slug']}/mail/drafts", json=body)
    assert response.status_code == 201, response.text
    return response.json()


async def _poll(db: Database, settings: Settings, world: dict[str, Any], account: str) -> Any:
    return await poll_mailbox(db, settings, Locks(), uuid.UUID(account), world["saga"])


# --- connecting ------------------------------------------------------------------------------


async def test_connecting_tests_the_login_finds_the_folders_and_never_returns_the_password(
    make_app: Callable[..., Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
    world: dict[str, Any],
) -> None:
    box = world["box"]
    async with signed_in(make_app, app_conn, world["saga"]) as client:
        response = await client.post(f"/api/o/{world['slug']}/mail/imap", json=_form(box))
        card = await client.get(f"/api/o/{world['slug']}/mail/imap")

    assert response.status_code == 200, response.text
    data = response.json()
    assert data["state"] == "connected" and data["linked_here"] is True
    assert data["account"]["email_address"] == box.address
    assert (data["account"]["host"], data["account"]["port"]) == (greenmail.HOST, greenmail.PORT)
    # GreenMail has no SPECIAL-USE: the Swedish names are found as fallbacks.
    assert (data["account"]["drafts_folder"], data["account"]["sent_folder"]) == (
        "Utkast",
        "Skickat",
    )
    assert data["sync"]["status"] == "pending"
    assert box.password not in response.text and box.password not in card.text
    assert card.json() == data

    (stored,) = await _rows(
        owner_conn,
        world["org"],
        "select c.password_enc, c.access_token_enc, a.provider from mail_account_credentials c"
        " join mail_accounts a on a.id = c.mail_account_id where a.user_id = %s",
        world["saga"],
    )
    assert stored["provider"] == "imap" and stored["access_token_enc"] is None
    assert stored["password_enc"] and box.password not in str(stored["password_enc"])
    (audit,) = await _rows(
        owner_conn,
        world["org"],
        "select metadata from audit_log where organization_id = %s"
        " and action = 'mail_account.connected'",
        world["org"],
    )
    assert audit["metadata"]["provider"] == "imap"
    assert audit["metadata"]["host"] == greenmail.HOST
    assert box.password not in str(audit["metadata"])


async def test_a_wrong_password_or_a_closed_port_is_explained_and_nothing_is_saved(
    make_app: Callable[..., Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
    world: dict[str, Any],
) -> None:
    box = world["box"]
    async with signed_in(make_app, app_conn, world["saga"]) as client:
        wrong = await client.post(
            f"/api/o/{world['slug']}/mail/imap",
            json=_form(box, password="fel-lösenord"),  # noqa: S106 - fictional
        )
        closed = await client.post(f"/api/o/{world['slug']}/mail/imap", json=_form(box, port=1))
        card = await client.get(f"/api/o/{world['slug']}/mail/imap")

    assert wrong.status_code == 422 and wrong.json()["error"]["code"] == "imap_auth_failed"
    assert "fel-lösenord" not in wrong.text
    assert closed.status_code == 422
    assert (closed.json()["error"]["code"], closed.json()["error"]["port"]) == (
        "imap_unreachable",
        1,
    )
    assert card.json()["state"] == "not_connected"
    assert (
        await _rows(
            owner_conn,
            world["org"],
            "select id from mail_accounts where user_id = %s",
            world["saga"],
        )
        == []
    )


async def test_without_a_drafts_folder_the_member_chooses_one(
    make_app: Callable[..., Any], app_conn: AppConnection, world: dict[str, Any], cert: Path
) -> None:
    box = greenmail.Mailbox.fresh(cert, "utan")
    box.create("Skr&AOQ-ppost", "Mina utkast", "Utkorgen")
    async with signed_in(make_app, app_conn, world["saga"]) as client:
        asked = await client.post(f"/api/o/{world['slug']}/mail/imap", json=_form(box))
        inbox = await client.post(
            f"/api/o/{world['slug']}/mail/imap", json=_form(box, drafts_folder="INBOX")
        )
        chosen = await client.post(
            f"/api/o/{world['slug']}/mail/imap", json=_form(box, drafts_folder="Mina utkast")
        )

    assert asked.status_code == 409
    error = asked.json()["error"]
    assert error["code"] == "imap_drafts_folder_required"
    # Modified UTF-7 decoded: what the member sees in their mail program. Never the inbox,
    # the junk folder or an outbox (a server may send what is put there, R1).
    assert "Mina utkast" in error["folders"]
    assert not {"INBOX", "Skräppost", "Utkorgen"} & set(error["folders"])
    assert inbox.status_code == 422, inbox.text
    assert inbox.json()["error"]["field"] == "drafts_folder"
    assert chosen.status_code == 200, chosen.text
    assert chosen.json()["account"]["drafts_folder"] == "Mina utkast"


# --- drafts ----------------------------------------------------------------------------------


async def test_a_draft_with_a_swedish_subject_lands_in_utkast_flagged_as_a_draft(
    make_app: Callable[..., Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
    world: dict[str, Any],
) -> None:
    async with signed_in(make_app, app_conn, world["saga"]) as client:
        await _connect(client, world)
        answer = await _draft(client, world, cc=[world["bertil"]])

    assert answer["open_method"] == "imap_draft"
    assert answer["kind"] == "server_draft_no_link"
    assert answer["status"] == "created" and answer.get("url") is None
    assert answer["mailto_url"].startswith("mailto:")

    (row,) = await _rows(
        owner_conn,
        world["org"],
        "select * from email_drafts where organization_id = %s",
        world["org"],
    )
    ((flags, message),) = world["box"].messages("Utkast")
    assert {"\\Draft", "\\Seen"} <= flags
    assert message["Subject"] == SUBJECT
    assert message["From"].addresses[0].addr_spec == world["box"].address
    assert [a.addr_spec for a in message["To"].addresses] == [world["asa"]]
    assert [a.addr_spec for a in message["Cc"].addresses] == [world["bertil"]]
    assert message["X-Algamo-CRM-Draft-Id"] == answer["draft_id"]
    assert message["Message-ID"] == row["internet_message_id"]
    assert row["provider_message_id"].startswith("imap:drafts:")
    text = message.get_body(("plain",))
    assert text is not None and "Välkommen till föreningens höstmöte" in text.get_content()


async def test_an_attachment_is_part_of_the_appended_draft(
    world: dict[str, Any], settings: Settings
) -> None:
    box = world["box"]
    provider = ImapProvider(settings)
    pdf = b"%PDF-1.4\n% fiktiv offert\n%%EOF\n"
    created = await provider.create_draft(
        ImapMailbox(
            login=ImapAccount(greenmail.HOST, greenmail.PORT, box.address, box.password),
            email_address=box.address,
            display_name="Saga Ström",
            drafts_folder="Utkast",
        ),
        DraftInput(
            to=(Address(world["asa"], "Åsa Öberg"),),
            cc=(),
            subject="Offert Ö-2026-001",
            body_html="<p>Hej Åsa!</p>",
            body_text="Hej Åsa!",
            correlation_id=str(uuid.uuid4()),
        ),
        [DraftAttachment("Offert Ö-2026-001.pdf", "application/pdf", pdf)],
    )

    assert created.has_attachments and created.web_link is None
    ((flags, message),) = box.messages("Utkast")
    assert "\\Draft" in flags
    assert message["From"].addresses[0].display_name == "Saga Ström"
    assert message["To"].addresses[0].display_name == "Åsa Öberg"
    (attachment,) = list(message.iter_attachments())
    assert attachment.get_filename() == "Offert Ö-2026-001.pdf"
    assert attachment.get_content() == pdf
    assert message["Message-ID"] == created.internet_message_id


# --- the poll: sent and replies --------------------------------------------------------------


async def test_a_draft_moved_to_skickat_is_sent_and_a_reply_closes_the_follow_up(
    make_app: Callable[..., Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
    db: Database,
    settings: Settings,
    world: dict[str, Any],
) -> None:
    box, org = world["box"], world["org"]
    async with signed_in(make_app, app_conn, world["saga"]) as client:
        card = await _connect(client, world)
        answer = await _draft(client, world)
    account = card["account"]["id"]
    # The member presses Send: the mail program files the same message in Skickat.
    ((_flags, draft),) = box.messages("Utkast")
    box.append("Skickat", draft.as_bytes(), "\\Seen")

    outcome = await _poll(db, settings, world, account)
    assert outcome.status == "synced", outcome

    (row,) = await _rows(
        owner_conn, org, "select * from email_drafts where id = %s", answer["draft_id"]
    )
    assert row["status"] == "sent"
    assert row["match_method"] in ("internet_message_id", "correlation_header")
    (sent,) = await _rows(
        owner_conn,
        org,
        "select * from outreach_events where organization_id = %s and type = 'sent'",
        org,
    )
    assert (sent["source"], sent["contact_id"]) == ("imap", world["contact"])
    (person,) = await _rows(
        owner_conn, org, "select outreach_status from people where id = %s", world["contact"]
    )
    assert person["outreach_status"] == "contacted"
    (follow_up,) = await _rows(
        owner_conn, org, "select * from follow_ups where organization_id = %s", org
    )
    assert follow_up["status"] == "open"

    # Åsa answers in the thread.
    box.append(
        "INBOX",
        greenmail.message(
            from_=f"Åsa Öberg <{world['asa']}>",
            to=box.address,
            subject=f"SV: {SUBJECT}",
            in_reply_to=draft["Message-ID"],
        ),
    )
    assert (await _poll(db, settings, world, account)).status == "synced"

    (reply,) = await _rows(
        owner_conn,
        org,
        "select * from outreach_events where organization_id = %s and type = 'reply'",
        org,
    )
    assert (reply["source"], reply["contact_id"]) == ("imap", world["contact"])
    (person,) = await _rows(
        owner_conn, org, "select outreach_status from people where id = %s", world["contact"]
    )
    assert person["outreach_status"] == "replied"
    # Out of "Följ upp idag": the follow-up is closed as answered.
    (follow_up,) = await _rows(
        owner_conn, org, "select * from follow_ups where organization_id = %s", org
    )
    assert (follow_up["status"], follow_up["resolution"]) == ("replied", "replied")
    changes = await _rows(
        owner_conn,
        org,
        "select new_value, actor_type, source from record_events where entity_id = %s"
        " and field = 'outreach_status' order by occurred_at, id",
        world["contact"],
    )
    # The history's actor is "IMAP-synk".
    assert [(c["new_value"], c["source"]) for c in changes] == [
        ("contacted", "imap_sync"),
        ("replied", "imap_sync"),
    ]
    (account_row,) = await _rows(
        owner_conn, org, "select last_synced_at from mail_accounts where id = %s", account
    )
    assert account_row["last_synced_at"] is not None


async def test_a_mail_program_that_recreates_the_message_is_matched_by_recipient_and_subject(
    make_app: Callable[..., Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
    db: Database,
    settings: Settings,
    world: dict[str, Any],
) -> None:
    box, org = world["box"], world["org"]
    async with signed_in(make_app, app_conn, world["saga"]) as client:
        account = (await _connect(client, world))["account"]["id"]
        answer = await _draft(client, world, subject="Sponsring 2027")
    # A new Message-ID and no correlation header: only the heuristic can tell.
    box.append(
        "Skickat",
        greenmail.message(
            from_=box.address,
            to=world["asa"],
            subject="SV:  sponsring 2027 ",
            # Date has whole seconds: a send is a moment after the draft, never before.
            when=datetime.now(UTC) + timedelta(seconds=5),
        ),
        "\\Seen",
    )
    assert (await _poll(db, settings, world, account)).status == "synced"

    (row,) = await _rows(
        owner_conn, org, "select * from email_drafts where id = %s", answer["draft_id"]
    )
    assert (row["status"], row["match_method"]) == ("sent", "heuristic")


async def test_an_auto_reply_is_recorded_but_never_counts_as_an_answer(
    make_app: Callable[..., Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
    db: Database,
    settings: Settings,
    world: dict[str, Any],
) -> None:
    box, org = world["box"], world["org"]
    async with signed_in(make_app, app_conn, world["saga"]) as client:
        account = (await _connect(client, world))["account"]["id"]
        await _draft(client, world)
    ((_flags, draft),) = box.messages("Utkast")
    box.append("Skickat", draft.as_bytes(), "\\Seen")
    box.append(
        "INBOX",
        greenmail.message(
            from_=world["asa"],
            to=box.address,
            subject=f"Autosvar: {SUBJECT}",
            in_reply_to=draft["Message-ID"],
            headers={"Auto-Submitted": "auto-replied"},
        ),
    )
    assert (await _poll(db, settings, world, account)).status == "synced"

    types = [
        e["type"]
        for e in await _rows(
            owner_conn,
            org,
            "select type from outreach_events where organization_id = %s order by occurred_at",
            org,
        )
    ]
    assert "reply" not in types and "auto_reply" in types
    (person,) = await _rows(
        owner_conn, org, "select outreach_status from people where id = %s", world["contact"]
    )
    assert person["outreach_status"] == "contacted"


async def test_a_new_uidvalidity_rescans_without_duplicates_and_bodies_are_never_stored(
    make_app: Callable[..., Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
    db: Database,
    settings: Settings,
    world: dict[str, Any],
) -> None:
    box, org = world["box"], world["org"]
    async with signed_in(make_app, app_conn, world["saga"]) as client:
        account = (await _connect(client, world))["account"]["id"]
    box.append(
        "INBOX",
        greenmail.message(
            from_=world["asa"],
            to=box.address,
            subject="Fråga om medlemskap",
            body="HEMLIG BRÖDTEXT som aldrig ska lagras",
        ),
    )
    box.append(
        "Skickat",
        greenmail.message(from_=box.address, to=world["bertil"], subject="Kallelse"),
        "\\Seen",
    )
    assert (await _poll(db, settings, world, account)).status == "synced"
    query = (
        "select id, subject, body_text, body_preview from email_messages"
        " where organization_id = %s order by subject"
    )
    first = await _rows(owner_conn, org, query, org)
    assert [m["subject"] for m in first] == ["Fråga om medlemskap", "Kallelse"]
    assert all(not m["body_text"] and not m["body_preview"] for m in first)

    # The server renumbered the folders (a migration, a restore): read 30 days again.
    async with in_context(app_conn, user_id=world["saga"]):
        cur = await app_conn.execute(
            "update imap_sync_states set uid_validity = uid_validity + 1000"
            " where mail_account_id = %s",
            (account,),
        )
        assert cur.rowcount == 2
    outcome = await _poll(db, settings, world, account)
    assert outcome.folders == {"inbox": "rescanned", "sentitems": "rescanned"}
    assert await _rows(owner_conn, org, query, org) == first
    states = await _rows(
        owner_conn,
        org,
        "select folder, status, last_uid from imap_sync_states where mail_account_id = %s"
        " order by folder",
        account,
    )
    assert [(s["folder"], s["status"]) for s in states] == [("inbox", "ok"), ("sentitems", "ok")]
    assert all(s["last_uid"] >= 1 for s in states)


async def test_a_refused_password_asks_for_a_new_one_and_the_new_one_is_tested(
    make_app: Callable[..., Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
    db: Database,
    settings: Settings,
    world: dict[str, Any],
) -> None:
    box, org = world["box"], world["org"]
    async with signed_in(make_app, app_conn, world["saga"]) as client:
        account = (await _connect(client, world))["account"]["id"]
        # The member changed the password at the email host; the CRM's is now wrong.
        old_password = box.password
        box.set_password("ett-annat-losen")
        assert (await _poll(db, settings, world, account)).status == "needs_reauth"
        card = (await client.get(f"/api/o/{world['slug']}/mail/imap")).json()
        assert card["needs_reauth"] is True and card["state"] == "needs_reauth"
        assert card["account"]["auth_failed_at"] is not None

        wrong = await client.put(
            f"/api/o/{world['slug']}/mail/imap/password", json={"password": old_password}
        )
        assert wrong.status_code == 422 and wrong.json()["error"]["code"] == "imap_auth_failed"
        fixed = await client.put(
            f"/api/o/{world['slug']}/mail/imap/password", json={"password": "ett-annat-losen"}
        )
    assert fixed.status_code == 200, fixed.text
    assert fixed.json()["state"] == "connected" and fixed.json()["needs_reauth"] is False
    actions = [
        r["action"]
        for r in await _rows(
            owner_conn,
            org,
            "select action from audit_log where organization_id = %s order by occurred_at",
            org,
        )
    ]
    assert "mail_account.password_updated" in actions


# --- one connection per mailbox: the Redis lock ----------------------------------------------


@pytest.fixture
async def redis(settings: Settings) -> AsyncIterator[Redis]:
    client = Redis.from_url(settings.redis_url.get_secret_value())
    try:
        yield client
    finally:
        await client.aclose()


async def test_a_draft_and_a_password_test_wait_for_the_mailbox_and_never_run_beside_a_poll(
    make_app: Callable[..., Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
    db: Database,
    settings: Settings,
    world: dict[str, Any],
    redis: Redis,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(lock, "WAIT_SECONDS", 0.5)
    box, org = world["box"], world["org"]
    draft_id = str(uuid.uuid4())
    body = {
        "draft_id": draft_id,
        "contact_id": str(world["contact"]),
        "to": [world["asa"]],
        "cc": [],
        "subject": SUBJECT,
        "body_text": BODY,
        "open_method": "outlook_web",
    }
    async with signed_in(make_app, app_conn, world["saga"]) as client:
        account = (await _connect(client, world))["account"]["id"]
        # Another session (a poll in the worker) holds the mailbox.
        await redis.set(lock_key(account), "en-annan-session", ex=60)
        assert (
            await poll_mailbox(db, settings, redis, uuid.UUID(account), world["saga"])
        ).status == "locked"
        busy = await client.post(f"/api/o/{world['slug']}/mail/drafts", json=body)
        password = await client.put(
            f"/api/o/{world['slug']}/mail/imap/password", json={"password": box.password}
        )
        assert box.messages("Utkast") == []
        (row,) = await _rows(
            owner_conn,
            org,
            "select status, status_reason from email_drafts where id = %s",
            draft_id,
        )
        assert (row["status"], row["status_reason"]) == ("failed", "mailbox_busy")

        # The poll is done: the same draft goes through, once.
        await redis.delete(lock_key(account))
        retried = await client.post(f"/api/o/{world['slug']}/mail/drafts", json=body)
    assert busy.status_code == 503, busy.text
    assert busy.json()["error"]["code"] == "mailbox_unavailable"
    assert busy.json()["error"]["reason"] == "mailbox_busy"
    assert password.status_code == 409 and password.json()["error"]["code"] == "mailbox_busy"
    assert retried.status_code in (200, 201), retried.text
    assert retried.json()["status"] == "created"
    assert len(box.messages("Utkast")) == 1
    # Every holder releases the lock: none is left behind.
    assert await redis.get(lock_key(account)) is None
    outcome = await poll_mailbox(db, settings, redis, uuid.UUID(account), world["saga"])
    assert outcome.status == "synced", outcome
    assert await redis.get(lock_key(account)) is None


# --- the tick, "Synka nu" and "Koppla från IMAP" --------------------------------------------


class _ArqRedis:
    def __init__(self) -> None:
        self.jobs: list[tuple[str, dict[str, Any]]] = []

    async def enqueue_job(self, name: str, **kwargs: Any) -> None:
        self.jobs.append((name, kwargs))


async def test_the_tick_enqueues_a_due_mailbox_and_skips_one_whose_folders_all_back_off(
    make_app: Callable[..., Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
    db: Database,
    settings: Settings,
    world: dict[str, Any],
) -> None:
    async with signed_in(make_app, app_conn, world["saga"]) as client:
        account = (await _connect(client, world))["account"]["id"]
    mine = (uuid.UUID(account), world["saga"])
    # Shared test database: other tests leave mailboxes behind, so ask for all of them.
    assert mine in await due_mailboxes(db, 500)

    redis = _ArqRedis()
    ctx = {"db": db, "settings": settings, "redis": redis, "job_id": "t", "job_try": 1}
    assert await imap_sync_tick(ctx) >= 1
    jobs = [(n, k) for n, k in redis.jobs if k["mail_account_id"] == account]
    assert [(n, k["_job_id"], k["user_id"]) for n, k in jobs] == [
        ("imap_sync_mailbox", f"imap-sync:{account}", str(world["saga"]))
    ]
    assert "@" not in str(redis.jobs)

    # One folder backing off: still due (the other one is polled).
    later = datetime.now(UTC) + timedelta(hours=1)
    async with in_context(app_conn, user_id=world["saga"]):
        await app_conn.execute(
            "insert into imap_sync_states (mail_account_id, user_id, folder, status,"
            " failure_count, retry_after) values (%s, %s, 'inbox', 'failing', 3, %s),"
            " (%s, %s, 'sentitems', 'ok', 0, null)",
            (account, world["saga"], later, account, world["saga"]),
        )
    assert mine in await due_mailboxes(db, 500)
    # Both backing off: not due until the first retry time.
    async with in_context(app_conn, user_id=world["saga"]):
        await app_conn.execute(
            "update imap_sync_states set status = 'failing', retry_after = %s"
            " where mail_account_id = %s and folder = 'sentitems'",
            (later, account),
        )
    assert mine not in await due_mailboxes(db, 500)
    # The poll state is the owner's (RLS): another member never sees it.
    other = await create_user(owner_conn)
    async with in_context(app_conn, user_id=other):
        cur = await app_conn.execute(
            "select count(*) as n from imap_sync_states where mail_account_id = %s", (account,)
        )
        assert await cur.fetchone() == {"n": 0}


async def test_a_folder_that_backs_off_keeps_the_mailbox_failing(
    make_app: Callable[..., Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
    db: Database,
    settings: Settings,
    world: dict[str, Any],
) -> None:
    """The inbox failed five times and waits; the Sent folder answers: not synced yet."""
    org = world["org"]
    async with signed_in(make_app, app_conn, world["saga"]) as client:
        account = (await _connect(client, world))["account"]["id"]
    async with in_context(app_conn, user_id=world["saga"]):
        await app_conn.execute(
            "insert into imap_sync_states (mail_account_id, user_id, folder, status,"
            " failure_count, retry_after, last_error) values"
            " (%s, %s, 'inbox', 'failing', 5, %s, 'unreachable')",
            (account, world["saga"], datetime.now(UTC) + timedelta(hours=1)),
        )
        await app_conn.execute(
            "update mail_accounts set status_reason = 'sync_failing' where id = %s", (account,)
        )
    outcome = await _poll(db, settings, world, account)
    assert outcome.folders == {"sentitems": "done"}
    (row,) = await _rows(
        owner_conn,
        org,
        "select last_synced_at, status_reason from mail_accounts where id = %s",
        account,
    )
    assert (row["last_synced_at"], row["status_reason"]) == (None, "sync_failing")


class _Queue:
    def __init__(self) -> None:
        self.jobs: list[tuple[str, dict[str, Any]]] = []

    async def enqueue(
        self, name: str, *, org_id: Any, _job_id: str | None = None, **kwargs: Any
    ) -> str:
        job_arguments(name, org_id, kwargs)
        self.jobs.append((name, {**kwargs, "_job_id": _job_id}))
        return _job_id or name


async def test_synka_nu_enqueues_the_poll_at_most_once_a_minute(
    make_app: Callable[..., Any], app_conn: AppConnection, world: dict[str, Any]
) -> None:
    async with make_app() as app:
        queue = _Queue()
        app.state.queue = queue
        client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
            headers={**CSRF_HEADER, "Origin": app.state.settings.app_base_url},
            timeout=60,
        )
        async with client:
            await sign_in(app_conn, client, world["saga"])
            account = (await _connect(client, world))["account"]["id"]
            first = await client.post(f"/api/o/{world['slug']}/mail/imap/sync")
            second = await client.post(f"/api/o/{world['slug']}/mail/imap/sync")

    assert first.status_code == 200, first.text
    assert first.json() == {"queued": True}
    assert queue.jobs == [
        (
            "imap_sync_mailbox",
            {
                "mail_account_id": account,
                "user_id": str(world["saga"]),
                "_job_id": f"imap-sync:{account}",
            },
        )
    ]
    assert second.status_code == 429
    assert second.json()["error"]["code"] == "sync_rate_limited"
    assert second.headers["Retry-After"] == "60"


async def test_koppla_fran_imap_deletes_the_password_and_the_poll_state_and_is_audited(
    make_app: Callable[..., Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
    db: Database,
    settings: Settings,
    world: dict[str, Any],
) -> None:
    org = world["org"]
    async with signed_in(make_app, app_conn, world["saga"]) as client:
        account = (await _connect(client, world))["account"]["id"]
        assert (await _poll(db, settings, world, account)).status == "synced"
        response = await client.post(f"/api/o/{world['slug']}/mail/imap/disconnect")
        card = await client.get(f"/api/o/{world['slug']}/mail/imap")

    assert response.status_code == 200, response.text
    assert response.json()["state"] == "not_connected"
    assert card.json()["state"] == "not_connected"
    (row,) = await _rows(
        owner_conn,
        org,
        "select status, deleted_at from mail_accounts where id = %s",
        account,
    )
    assert row["status"] == "disconnected" and row["deleted_at"] is not None
    for table in ("mail_account_credentials", "imap_sync_states"):
        assert (
            await _rows(
                owner_conn,
                org,
                f"select 1 from {table} where mail_account_id = %s",  # noqa: S608 - fixed names
                account,
            )
            == []
        ), table
    assert (
        await _rows(
            owner_conn,
            org,
            "select 1 from mail_account_org_links where mail_account_id = %s"
            " and deleted_at is null",
            account,
        )
        == []
    )
    (audit,) = await _rows(
        owner_conn,
        org,
        "select actor_user_id, metadata from audit_log where organization_id = %s"
        " and action = 'mail_account.disconnected' and target_id = %s",
        org,
        account,
    )
    assert audit["actor_user_id"] == world["saga"]
    assert (audit["metadata"]["provider"], audit["metadata"]["reason"]) == ("imap", "user")
    # A disconnected mailbox is never polled again.
    assert (await _poll(db, settings, world, account)).status == "inactive"


# --- logs ------------------------------------------------------------------------------------


async def test_the_password_never_reaches_a_log(
    make_app: Callable[..., Any],
    app_conn: AppConnection,
    db: Database,
    settings: Settings,
    world: dict[str, Any],
    caplog: pytest.LogCaptureFixture,
) -> None:
    box = world["box"]
    first = box.password
    wrong = "fel-losenord-" + uuid.uuid4().hex[:8]
    second = "ett-nytt-" + uuid.uuid4().hex[:8]
    with caplog.at_level(logging.DEBUG):
        async with signed_in(make_app, app_conn, world["saga"]) as client:
            failed = await client.post(
                f"/api/o/{world['slug']}/mail/imap", json=_form(box, password=wrong)
            )
            account = (await _connect(client, world))["account"]["id"]
            # The member changes the password at the email host: the poll is refused.
            box.set_password(second)
            box.create("Utkast", "Skickat")  # GreenMail makes a new user for it
            assert (await _poll(db, settings, world, account)).status == "needs_reauth"
            refused = await client.put(
                f"/api/o/{world['slug']}/mail/imap/password", json={"password": wrong}
            )
            fixed = await client.put(
                f"/api/o/{world['slug']}/mail/imap/password", json={"password": second}
            )
            assert (await _poll(db, settings, world, account)).status == "synced"
            await _draft(client, world)

    assert fixed.status_code == 200, fixed.text
    assert failed.status_code == 422 and refused.status_code == 422
    assert caplog.records, "nothing was logged"
    text = caplog.text + " ".join(str(r.__dict__) for r in caplog.records)
    for secret in (first, wrong, second):
        assert secret not in text
