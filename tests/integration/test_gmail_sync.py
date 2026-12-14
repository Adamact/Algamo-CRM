"""Gmail metadata sync (#125) against Postgres, with Google faked (tests/integration/
gmail_fake.py): connecting with exactly `gmail.metadata`, a refused grant, encrypted
tokens and their refresh, the first 30-day read and the incremental history, sent and reply
detection through the shared pipeline, backoff, and disconnecting. Nothing is ever sent
(R1): the tests play Gmail by adding messages to the fake mailbox."""

import asyncio
import json
import logging
import uuid
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI

from crm.core.config import Settings, get_settings
from crm.core.db import Database
from crm.mail.google import client as gmail_client
from crm.mail.google.scopes import FORBIDDEN_GOOGLE_SCOPES
from crm.mail.google.sync import GmailTokens, sync_mailbox
from crm.mail.repo.accounts import mail_sync_tx
from crm.mail.tokens import get_valid_access_token
from crm.main import create_app
from crm.security.csrf import CSRF_HEADER
from crm.worker.jobs.gmail_sync import due_mailboxes, gmail_sync_tick
from crm.worker.queue import job_arguments

from .conftest import AppConnection, HarnessDatabase
from .gmail_fake import METADATA, FakeGoogle
from .tenancy import add_member, create_org, create_user, in_context, sign_in

pytestmark = pytest.mark.integration

SUBJECT = "Hej Åsa, välkommen till Örebro!"
BODY = "Hej Åsa,\n\nVälkommen till föreningens höstmöte i Örebro.\n\nHälsningar Saga"


class Queue:
    def __init__(self) -> None:
        self.jobs: list[tuple[str, dict[str, Any]]] = []

    async def enqueue(
        self, name: str, *, org_id: Any, _job_id: str | None = None, **kwargs: Any
    ) -> str:
        job_arguments(name, org_id, kwargs)
        self.jobs.append((name, {**kwargs, "_job_id": _job_id}))
        return _job_id or name


@pytest.fixture
def settings(test_database: HarnessDatabase, monkeypatch: pytest.MonkeyPatch) -> Settings:
    monkeypatch.setenv("DATABASE_URL", test_database.app_url)
    monkeypatch.setenv("TOKEN_ENCRYPTION_KEYS", Fernet.generate_key().decode())
    monkeypatch.setenv("GDPR_SUPPRESSION_KEY", "fiktiv-nyckel-" + "x" * 32)
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "fiktiv-klient.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "fiktiv-klienthemlighet")
    monkeypatch.setenv("GMAIL_SYNC_ENABLED", "true")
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
def google() -> Iterator[FakeGoogle]:
    fake = FakeGoogle(address=f"saga.lind.{uuid.uuid4().hex[:6]}@example.com")
    gmail_client.use_transport(fake.transport())
    try:
        yield fake
    finally:
        gmail_client.use_transport(None)


@pytest.fixture
def make_app(settings: Settings) -> Callable[..., Any]:
    @asynccontextmanager
    async def factory() -> AsyncIterator[FastAPI]:
        application = create_app()
        async with application.router.lifespan_context(application):
            application.state.queue = Queue()
            yield application

    return factory


@asynccontextmanager
async def signed_in(
    make_app: Callable[..., Any], app_conn: AppConnection, user: uuid.UUID
) -> AsyncIterator[tuple[httpx.AsyncClient, FastAPI]]:
    async with make_app() as app:
        client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
            headers={**CSRF_HEADER, "Origin": app.state.settings.app_base_url},
            timeout=60,
        )
        async with client:
            await sign_in(app_conn, client, user)
            yield client, app


async def contact(owner: AppConnection, org: uuid.UUID, first: str, address: str) -> uuid.UUID:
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
async def world(owner_conn: AppConnection) -> dict[str, Any]:
    """Saga is a member of A; Åsa is A's contact."""
    tag = uuid.uuid4().hex[:8]
    slug = f"gmail-{tag}"
    org = await create_org(owner_conn, "Gmail-föreningen", slug)
    saga = await create_user(owner_conn)
    await add_member(owner_conn, org, saga)
    asa = f"asa.oberg.{tag}@example.com"
    return {
        "org": org,
        "slug": slug,
        "saga": saga,
        "asa": asa,
        "contact": await contact(owner_conn, org, "Åsa", asa),
    }


async def start(client: httpx.AsyncClient, slug: str) -> dict[str, list[str]]:
    response = await client.get(f"/api/o/{slug}/mail/google/connect")
    assert response.status_code == 302, response.text
    location = response.headers["location"]
    assert location.startswith("https://accounts.google.com/o/oauth2/v2/auth?")
    return parse_qs(urlsplit(location).query)


async def callback(client: httpx.AsyncClient, state: str, **params: str) -> str:
    response = await client.get(
        "/api/mail/google/callback", params={"state": state, "code": "fiktiv-kod", **params}
    )
    assert response.status_code == 302
    return str(response.headers["location"])


async def connect(client: httpx.AsyncClient, slug: str) -> dict[str, Any]:
    location = await callback(client, (await start(client, slug))["state"][0])
    assert location == f"/o/{slug}/settings/email?gmail=connected", location
    card = await client.get(f"/api/o/{slug}/mail/google")
    assert card.status_code == 200
    return card.json()


async def prepare(client: httpx.AsyncClient, world: dict[str, Any]) -> str:
    """ "Öppna i Gmail" for Åsa: a prepared email the member sends from Gmail (#124)."""
    prepared = await client.post(
        f"/api/o/{world['slug']}/mail/drafts",
        json={
            "draft_id": str(uuid.uuid4()),
            "contact_id": str(world["contact"]),
            "to": [world["asa"]],
            "cc": [],
            "subject": SUBJECT,
            "body_text": BODY,
            "open_method": "gmail",
        },
    )
    assert prepared.status_code == 201, prepared.text
    assert prepared.json()["status"] == "created"
    return str(prepared.json()["draft_id"])


async def rows(conn: AppConnection, org: uuid.UUID | None, query: str, *params: Any) -> list[Any]:
    async with in_context(conn, org_id=org):
        cur = await conn.execute(query.encode(), params)
        return await cur.fetchall()


async def user_rows(conn: AppConnection, user: uuid.UUID, query: str, *params: Any) -> list[Any]:
    async with in_context(conn, user_id=user):
        cur = await conn.execute(query.encode(), params)
        return await cur.fetchall()


async def run(db: Database, settings: Settings, world: dict[str, Any], account: str) -> Any:
    return await sync_mailbox(db, settings, uuid.UUID(account), world["saga"])


async def clear_backoff(owner: AppConnection, user: uuid.UUID, account: str) -> None:
    async with in_context(owner, user_id=user):
        await owner.execute(
            "update gmail_sync_states set retry_after = null where mail_account_id = %s",
            (account,),
        )


# --- connecting ------------------------------------------------------------------------------


async def test_the_authorization_url_asks_for_gmail_metadata_only(
    make_app: Callable[..., Any], app_conn: AppConnection, world: dict[str, Any], google: FakeGoogle
) -> None:
    async with signed_in(make_app, app_conn, world["saga"]) as (client, _app):
        card = (await client.get(f"/api/o/{world['slug']}/mail/google")).json()
        params = await start(client, world["slug"])
    assert (card["available"], card["state"], card["account"]) == (True, "not_connected", None)
    assert params["scope"] == [METADATA]
    assert params["access_type"] == ["offline"]
    assert params["prompt"] == ["consent"]
    assert params["include_granted_scopes"] == ["false"]
    assert params["code_challenge_method"] == ["S256"]
    assert params["response_type"] == ["code"]
    assert params["redirect_uri"][0].endswith("/api/mail/google/callback")
    assert len(params["code_challenge"][0]) >= 43


async def test_without_the_switch_there_is_no_gmail_connection(
    make_app: Callable[..., Any],
    app_conn: AppConnection,
    world: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GMAIL_SYNC_ENABLED", "false")
    get_settings.cache_clear()
    async with signed_in(make_app, app_conn, world["saga"]) as (client, _app):
        card = (await client.get(f"/api/o/{world['slug']}/mail/google")).json()
        response = await client.get(f"/api/o/{world['slug']}/mail/google/connect")
    assert card["available"] is False
    assert response.status_code == 302
    assert response.headers["location"].endswith("?gmail_error=gmail_not_available")


async def test_connecting_stores_encrypted_tokens_and_one_link_and_starts_the_first_sync(
    make_app: Callable[..., Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
    world: dict[str, Any],
    google: FakeGoogle,
) -> None:
    org = world["org"]
    async with signed_in(make_app, app_conn, world["saga"]) as (client, app):
        card = await connect(client, world["slug"])
        queue: Queue = app.state.queue
    account = card["account"]["id"]
    assert card["state"] == "connected" and card["linked_here"] is True
    assert card["account"]["email_address"] == google.address
    assert card["account"]["provider"] == "google"
    assert card["sync"] is None
    # Never a token in an answer.
    assert "fiktiv-refresh" not in json.dumps(card) and "ya29" not in json.dumps(card)

    (stored,) = await user_rows(
        owner_conn,
        world["saga"],
        "select provider, provider_account_id, granted_scopes from mail_accounts"
        " where user_id = %s and deleted_at is null",
        world["saga"],
    )
    assert (stored["provider"], stored["provider_account_id"]) == ("google", google.address)
    assert stored["granted_scopes"] == [METADATA]
    (raw,) = await user_rows(
        owner_conn,
        world["saga"],
        "select row_to_json(c)::text as raw from mail_account_credentials c where user_id = %s",
        world["saga"],
    )
    # Encrypted: neither the access token nor the refresh token is in the row as text.
    for token in google.issued:
        assert token not in raw["raw"]
    assert "fiktiv-refresh" not in raw["raw"]
    (link,) = await rows(
        owner_conn,
        org,
        "select organization_id from mail_account_org_links where mail_account_id = %s"
        " and deleted_at is null",
        account,
    )
    assert link["organization_id"] == org
    (audit,) = await rows(
        owner_conn,
        org,
        "select metadata from audit_log where organization_id = %s"
        " and action = 'mail_account.connected'",
        org,
    )
    assert audit["metadata"] == {"email_address": google.address, "provider": "google"}
    # The first sync starts right away.
    assert queue.jobs == [
        (
            "gmail_sync_mailbox",
            {
                "mail_account_id": account,
                "user_id": str(world["saga"]),
                "_job_id": f"gmail-sync:{account}",
            },
        )
    ]


@pytest.mark.parametrize(
    "extra",
    [
        "https://www.googleapis.com/auth/gmail.readonly",
        sorted(s for s in FORBIDDEN_GOOGLE_SCOPES if "readonly" not in s)[0],
    ],
)
async def test_a_grant_with_a_forbidden_scope_is_revoked_and_nothing_is_stored(
    make_app: Callable[..., Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
    world: dict[str, Any],
    google: FakeGoogle,
    extra: str,
) -> None:
    google.scope = f"{METADATA} {extra}"
    async with signed_in(make_app, app_conn, world["saga"]) as (client, app):
        location = await callback(client, (await start(client, world["slug"]))["state"][0])
        card = (await client.get(f"/api/o/{world['slug']}/mail/google")).json()
        queue: Queue = app.state.queue
    assert location == f"/o/{world['slug']}/settings/email?gmail_error=gmail_forbidden_scope"
    assert card["state"] == "not_connected"
    assert queue.jobs == []
    # Revoked at Google, and no Gmail call was made with it.
    assert len(google.revoked) == 1 and google.revoked[0].startswith("1//fiktiv-refresh")
    assert google.gmail_requests() == []
    stored = await user_rows(
        owner_conn,
        world["saga"],
        "select count(*) as n from mail_accounts where user_id = %s",
        world["saga"],
    )
    assert stored[0]["n"] == 0
    creds = await user_rows(
        owner_conn,
        world["saga"],
        "select count(*) as n from mail_account_credentials where user_id = %s",
        world["saga"],
    )
    assert creds[0]["n"] == 0
    (audit,) = await rows(
        owner_conn,
        world["org"],
        "select actor_user_id, metadata from audit_log where organization_id = %s"
        " and action = 'mail_account.connect_refused'",
        world["org"],
    )
    assert audit["actor_user_id"] == world["saga"]
    assert audit["metadata"] == {"provider": "google", "reason": "forbidden_scope"}


async def test_a_grant_without_the_metadata_scope_or_a_cancel_stores_nothing(
    make_app: Callable[..., Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
    world: dict[str, Any],
    google: FakeGoogle,
) -> None:
    # The member unticked "Visa e-postmeddelandenas metadata" on Google's consent screen.
    google.scope = "openid"
    async with signed_in(make_app, app_conn, world["saga"]) as (client, _app):
        missing = await callback(client, (await start(client, world["slug"]))["state"][0])
        state = (await start(client, world["slug"]))["state"][0]
        response = await client.get(
            "/api/mail/google/callback", params={"state": state, "error": "access_denied"}
        )
        replayed = await callback(client, state)
    assert missing.endswith("?gmail_error=gmail_scope_missing")
    assert len(google.revoked) == 1
    assert response.headers["location"].endswith("?gmail_error=cancelled")
    # The state is single use.
    assert replayed == "/?gmail_error=state_invalid"
    stored = await user_rows(
        owner_conn,
        world["saga"],
        "select count(*) as n from mail_accounts where user_id = %s",
        world["saga"],
    )
    assert stored[0]["n"] == 0


# --- syncing ---------------------------------------------------------------------------------


async def test_the_first_sync_reads_30_days_of_sent_and_inbox_and_never_a_body(
    make_app: Callable[..., Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
    db: Database,
    settings: Settings,
    world: dict[str, Any],
    google: FakeGoogle,
) -> None:
    now = datetime.now(UTC)
    me, asa = google.address, world["asa"]
    google.add(
        sender=me,
        to=[asa],
        subject="Sponsring 2027",
        labels=("SENT",),
        when=now - timedelta(days=2),
    )
    google.add(
        sender=asa,
        to=[me],
        subject="SV: Sponsring 2027",
        labels=("INBOX",),
        when=now - timedelta(days=1),
    )
    google.add(
        sender=me, to=[asa], subject="Gammalt", labels=("SENT",), when=now - timedelta(days=40)
    )
    google.add(sender=me, to=[asa], subject="Utkast", labels=("DRAFT",), when=now)
    google.add(sender=asa, to=[me], subject="Skräp", labels=("SPAM",), when=now)
    async with signed_in(make_app, app_conn, world["saga"]) as (client, _app):
        account = (await connect(client, world["slug"]))["account"]["id"]

    outcome = await run(db, settings, world, account)
    assert (outcome.status, outcome.mode, outcome.messages) == ("synced", "full", 2)

    messages = await rows(
        owner_conn,
        world["org"],
        "select subject, direction, body_text, body_preview from email_messages"
        " where organization_id = %s order by subject",
        world["org"],
    )
    assert {(m["subject"], m["direction"]) for m in messages} == {
        ("SV: Sponsring 2027", "inbound"),
        ("Sponsring 2027", "outbound"),
    }
    # The scope cannot read a body; Google's snippet is dropped too.
    assert all(m["body_text"] is None and m["body_preview"] in ("", None) for m in messages)
    sources = await rows(
        owner_conn,
        world["org"],
        "select provider_message_id, folder_id from email_message_sources"
        " where organization_id = %s",
        world["org"],
    )
    assert {s["folder_id"] for s in sources} == {"inbox", "sentitems"}
    assert all(s["provider_message_id"].startswith("gmail:") for s in sources)
    # Only GETs, and only metadata.
    calls = google.gmail_requests()
    assert calls and all(method == "GET" for method, _url in calls)
    assert all("format=metadata" in url for _m, url in calls if "/messages/" in url)
    (state,) = await user_rows(
        owner_conn,
        world["saga"],
        "select history_id, status, last_full_sync_at from gmail_sync_states"
        " where mail_account_id = %s",
        account,
    )
    assert state["status"] == "ok" and state["last_full_sync_at"] is not None
    assert state["history_id"] == str(google.history_id)
    (row,) = await user_rows(
        owner_conn, world["saga"], "select last_synced_at from mail_accounts where id = %s", account
    )
    assert row["last_synced_at"] is not None


async def test_a_gmail_send_starts_the_timer_and_a_reply_closes_the_follow_up(
    make_app: Callable[..., Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
    db: Database,
    settings: Settings,
    world: dict[str, Any],
    google: FakeGoogle,
) -> None:
    org = world["org"]
    async with signed_in(make_app, app_conn, world["saga"]) as (client, _app):
        account = (await connect(client, world["slug"]))["account"]["id"]
        draft_id = await prepare(client, world)
    assert (await run(db, settings, world, account)).mode == "full"

    # Saga presses Skicka in the Gmail compose window: Gmail files a new message in Skickat.
    sent = google.add(sender=google.address, to=[world["asa"]], subject=SUBJECT, labels=("SENT",))
    outcome = await run(db, settings, world, account)
    assert (outcome.status, outcome.mode, outcome.messages) == ("synced", "incremental", 1)

    (draft,) = await rows(owner_conn, org, "select * from email_drafts where id = %s", draft_id)
    assert (draft["status"], draft["match_method"]) == ("sent", "heuristic")
    (event,) = await rows(
        owner_conn,
        org,
        "select * from outreach_events where organization_id = %s and type = 'sent'",
        org,
    )
    assert (event["source"], event["contact_id"]) == ("gmail", world["contact"])
    (follow_up,) = await rows(
        owner_conn, org, "select * from follow_ups where organization_id = %s", org
    )
    assert follow_up["status"] == "open"

    # Åsa answers in the thread.
    google.add(
        sender=f"Åsa Öberg <{world['asa']}>",
        to=[google.address],
        subject=f"SV: {SUBJECT}",
        labels=("INBOX", "UNREAD"),
        in_reply_to=sent.headers["Message-ID"],
    )
    assert (await run(db, settings, world, account)).status == "synced"
    (reply,) = await rows(
        owner_conn,
        org,
        "select * from outreach_events where organization_id = %s and type = 'reply'",
        org,
    )
    assert (reply["source"], reply["contact_id"]) == ("gmail", world["contact"])
    (follow_up,) = await rows(
        owner_conn, org, "select * from follow_ups where organization_id = %s", org
    )
    assert (follow_up["status"], follow_up["resolution"]) == ("replied", "replied")
    changes = await rows(
        owner_conn,
        org,
        "select new_value, source from record_events where entity_id = %s"
        " and field = 'outreach_status' order by occurred_at, id",
        world["contact"],
    )
    # The history's actor is "Gmail-synk".
    assert [(c["new_value"], c["source"]) for c in changes] == [
        ("contacted", "gmail_sync"),
        ("replied", "gmail_sync"),
    ]


async def test_an_auto_reply_is_recorded_but_never_counts_as_an_answer(
    make_app: Callable[..., Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
    db: Database,
    settings: Settings,
    world: dict[str, Any],
    google: FakeGoogle,
) -> None:
    org = world["org"]
    async with signed_in(make_app, app_conn, world["saga"]) as (client, _app):
        account = (await connect(client, world["slug"]))["account"]["id"]
        await prepare(client, world)
    sent = google.add(sender=google.address, to=[world["asa"]], subject=SUBJECT, labels=("SENT",))
    google.add(
        sender=world["asa"],
        to=[google.address],
        subject=f"Autosvar: {SUBJECT}",
        labels=("INBOX",),
        in_reply_to=sent.headers["Message-ID"],
        headers={"Auto-Submitted": "auto-replied"},
    )
    assert (await run(db, settings, world, account)).status == "synced"
    types = [
        e["type"]
        for e in await rows(
            owner_conn,
            org,
            "select type from outreach_events where organization_id = %s order by occurred_at",
            org,
        )
    ]
    assert "reply" not in types and {"sent", "auto_reply"} <= set(types)
    (person,) = await rows(
        owner_conn, org, "select outreach_status from people where id = %s", world["contact"]
    )
    assert person["outreach_status"] == "contacted"
    (follow_up,) = await rows(
        owner_conn, org, "select status from follow_ups where organization_id = %s", org
    )
    assert follow_up["status"] == "open"


async def test_expired_history_reads_the_30_days_again_without_duplicates(
    make_app: Callable[..., Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
    db: Database,
    settings: Settings,
    world: dict[str, Any],
    google: FakeGoogle,
) -> None:
    org = world["org"]
    google.add(sender=google.address, to=[world["asa"]], subject="Första", labels=("SENT",))
    async with signed_in(make_app, app_conn, world["saga"]) as (client, _app):
        account = (await connect(client, world["slug"]))["account"]["id"]
    assert (await run(db, settings, world, account)).mode == "full"
    google.add(sender=world["asa"], to=[google.address], subject="Andra", labels=("INBOX",))
    # Gmail no longer has the history the stored id points at.
    google.oldest_history = google.history_id + 1

    outcome = await run(db, settings, world, account)
    assert (outcome.status, outcome.mode, outcome.messages) == ("synced", "resync", 2)
    counted = await rows(
        owner_conn,
        org,
        "select count(*) as n, count(distinct dedupe_key) as d from email_messages"
        " where organization_id = %s",
        org,
    )
    assert (counted[0]["n"], counted[0]["d"]) == (2, 2)
    sources = await rows(
        owner_conn,
        org,
        "select count(*) as n from email_message_sources where organization_id = %s",
        org,
    )
    assert sources[0]["n"] == 2
    (state,) = await user_rows(
        owner_conn,
        world["saga"],
        "select status, history_id from gmail_sync_states where mail_account_id = %s",
        account,
    )
    assert (state["status"], state["history_id"]) == ("ok", str(google.history_id))


async def test_two_members_store_a_shared_message_once_in_their_organization(
    make_app: Callable[..., Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
    db: Database,
    settings: Settings,
    world: dict[str, Any],
    google: FakeGoogle,
) -> None:
    org = world["org"]
    nils = await create_user(owner_conn)
    await add_member(owner_conn, org, nils)
    second = FakeGoogle(address=f"nils.ek.{uuid.uuid4().hex[:6]}@example.com")
    shared_id = f"<{uuid.uuid4().hex}@mail.example.com>"
    for box in (google, second):
        box.add(
            sender=world["asa"],
            to=[google.address, second.address],
            subject="Till er båda",
            labels=("INBOX",),
            message_id=shared_id,
        )
    async with signed_in(make_app, app_conn, world["saga"]) as (client, _app):
        saga_account = (await connect(client, world["slug"]))["account"]["id"]
    assert (await run(db, settings, world, saga_account)).status == "synced"
    gmail_client.use_transport(second.transport())
    async with signed_in(make_app, app_conn, nils) as (client, _app):
        nils_account = (await connect(client, world["slug"]))["account"]["id"]
    outcome = await sync_mailbox(db, settings, uuid.UUID(nils_account), nils)
    assert outcome.status == "synced"

    messages = await rows(
        owner_conn,
        org,
        "select id from email_messages where organization_id = %s and internet_message_id = %s",
        org,
        shared_id,
    )
    assert len(messages) == 1
    sources = await rows(
        owner_conn,
        org,
        "select mail_account_id from email_message_sources where email_message_id = %s",
        messages[0]["id"],
    )
    assert {str(s["mail_account_id"]) for s in sources} == {saga_account, nils_account}


async def test_rate_limits_back_off_and_an_expired_grant_needs_a_new_connection(
    make_app: Callable[..., Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
    db: Database,
    settings: Settings,
    world: dict[str, Any],
    google: FakeGoogle,
) -> None:
    async with signed_in(make_app, app_conn, world["saga"]) as (client, _app):
        account = (await connect(client, world["slug"]))["account"]["id"]
    google.rate_limited = 1
    before = datetime.now(UTC)
    outcome = await run(db, settings, world, account)
    assert outcome.status == "failed"
    (state,) = await user_rows(
        owner_conn,
        world["saga"],
        "select status, failure_count, retry_after, last_error from gmail_sync_states"
        " where mail_account_id = %s",
        account,
    )
    assert (state["status"], state["failure_count"], state["last_error"]) == (
        "failed",
        1,
        "rate_limited",
    )
    # At least the 120 seconds Retry-After asked for (the first backoff step is 5 minutes).
    assert state["retry_after"] >= before + timedelta(minutes=5)
    assert (await run(db, settings, world, account)).status == "backoff"
    assert uuid.UUID(account) not in [a for a, _u in await due_mailboxes(db, 500)]

    # The grant expires: the access token is refused and Google refuses the refresh.
    await clear_backoff(owner_conn, world["saga"], account)
    google.expired_tokens.update(google.issued)
    google.refresh_error = "invalid_grant"
    assert (await run(db, settings, world, account)).status == "needs_reauth"
    (row,) = await user_rows(
        owner_conn,
        world["saga"],
        "select status, status_reason from mail_accounts where id = %s",
        account,
    )
    assert (row["status"], row["status_reason"]) == ("needs_reauth", "invalid_grant")
    async with signed_in(make_app, app_conn, world["saga"]) as (client, _app):
        card = (await client.get(f"/api/o/{world['slug']}/mail/google")).json()
    assert (card["state"], card["needs_reauth"]) == ("needs_reauth", True)
    assert card["sync"]["status"] == "auth_failed"
    (change,) = await rows(
        owner_conn,
        world["org"],
        "select new_value, source from record_events where entity_id = %s and field = 'status'",
        account,
    )
    assert (change["new_value"], change["source"]) == ("needs_reauth", "gmail_sync")

    # "Återanslut" with the same account: active again, and the sync starts afresh.
    google.refresh_error = None
    async with signed_in(make_app, app_conn, world["saga"]) as (client, _app):
        card = await connect(client, world["slug"])
    assert (card["state"], card["needs_reauth"], card["sync"]) == ("connected", False, None)
    assert (await run(db, settings, world, account)).status == "synced"


async def test_a_refused_token_is_refreshed_once_and_parallel_refreshes_agree(
    make_app: Callable[..., Any],
    app_conn: AppConnection,
    db: Database,
    settings: Settings,
    world: dict[str, Any],
    google: FakeGoogle,
) -> None:
    async with signed_in(make_app, app_conn, world["saga"]) as (client, _app):
        account = (await connect(client, world["slug"]))["account"]["id"]
    # Still valid for an hour by its expiry, but Gmail refuses it: one refresh, then on.
    google.expired_tokens.update(google.issued)
    assert (await run(db, settings, world, account)).status == "synced"
    assert google.refreshes == 1

    tokens = await asyncio.gather(
        *(
            get_valid_access_token(
                db,
                settings,
                GmailTokens(settings),
                world["saga"],
                uuid.UUID(account),
                force_refresh=True,
            )
            for _ in range(2)
        )
    )
    # One refresh for both callers: the second found the first one's token.
    assert google.refreshes == 2
    assert tokens[0] == tokens[1] == google.issued[-1]


async def test_synka_nu_enqueues_the_sync_at_most_once_a_minute(
    make_app: Callable[..., Any], app_conn: AppConnection, world: dict[str, Any], google: FakeGoogle
) -> None:
    async with signed_in(make_app, app_conn, world["saga"]) as (client, app):
        account = (await connect(client, world["slug"]))["account"]["id"]
        queue: Queue = app.state.queue
        queue.jobs.clear()
        first = await client.post(f"/api/o/{world['slug']}/mail/google/sync")
        second = await client.post(f"/api/o/{world['slug']}/mail/google/sync")
    assert first.status_code == 200, first.text
    assert first.json() == {"queued": True}
    assert queue.jobs == [
        (
            "gmail_sync_mailbox",
            {
                "mail_account_id": account,
                "user_id": str(world["saga"]),
                "_job_id": f"gmail-sync:{account}",
            },
        )
    ]
    assert second.status_code == 429
    assert second.json()["error"]["code"] == "sync_rate_limited"


async def test_the_tick_enqueues_due_gmail_mailboxes(
    make_app: Callable[..., Any],
    app_conn: AppConnection,
    db: Database,
    settings: Settings,
    world: dict[str, Any],
    google: FakeGoogle,
) -> None:
    async with signed_in(make_app, app_conn, world["saga"]) as (client, _app):
        account = (await connect(client, world["slug"]))["account"]["id"]

    class Redis:
        def __init__(self) -> None:
            self.jobs: list[dict[str, Any]] = []

        async def enqueue_job(self, name: str, **kwargs: Any) -> None:
            self.jobs.append({"name": name, **kwargs})

    redis = Redis()
    enqueued = await gmail_sync_tick({"db": db, "settings": settings, "redis": redis})
    assert enqueued >= 1
    mine = [j for j in redis.jobs if j["mail_account_id"] == account]
    assert mine and mine[0]["name"] == "gmail_sync_mailbox"
    assert mine[0]["_job_id"] == f"gmail-sync:{account}"


async def test_koppla_fran_gmail_revokes_the_grant_and_keeps_the_history(
    make_app: Callable[..., Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
    db: Database,
    settings: Settings,
    world: dict[str, Any],
    google: FakeGoogle,
) -> None:
    org = world["org"]
    google.add(sender=google.address, to=[world["asa"]], subject="Sponsring", labels=("SENT",))
    async with signed_in(make_app, app_conn, world["saga"]) as (client, _app):
        account = (await connect(client, world["slug"]))["account"]["id"]
        assert (await run(db, settings, world, account)).status == "synced"
        response = await client.post(f"/api/o/{world['slug']}/mail/google/disconnect")
    assert response.status_code == 200, response.text
    assert response.json()["state"] == "not_connected"
    assert len(google.revoked) == 1 and google.revoked[0].startswith("1//fiktiv-refresh")
    for table in ("mail_account_credentials", "gmail_sync_states"):
        (count,) = await user_rows(
            owner_conn,
            world["saga"],
            f"select count(*) as n from {table} where mail_account_id = %s",  # noqa: S608
            account,
        )
        assert count["n"] == 0, table
    (row,) = await user_rows(
        owner_conn,
        world["saga"],
        "select status, deleted_at from mail_accounts where id = %s",
        account,
    )
    assert row["status"] == "disconnected" and row["deleted_at"] is not None
    # The synced metadata stays on the records as history.
    kept = await rows(
        owner_conn, org, "select count(*) as n from email_messages where organization_id = %s", org
    )
    assert kept[0]["n"] == 1
    (audit,) = await rows(
        owner_conn,
        org,
        "select metadata from audit_log where organization_id = %s"
        " and action = 'mail_account.disconnected'",
        org,
    )
    assert audit["metadata"]["provider"] == "google"


async def test_no_token_address_or_subject_reaches_a_log(
    make_app: Callable[..., Any],
    app_conn: AppConnection,
    db: Database,
    settings: Settings,
    world: dict[str, Any],
    google: FakeGoogle,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    google.add(sender=world["asa"], to=[google.address], subject=SUBJECT, labels=("INBOX",))
    async with signed_in(make_app, app_conn, world["saga"]) as (client, _app):
        account = (await connect(client, world["slug"]))["account"]["id"]
    google.rate_limited = 1
    await run(db, settings, world, account)
    await clear_backoff_via_db(db, world, account)
    assert (await run(db, settings, world, account)).status == "synced"
    logged = "\n".join(f"{record.getMessage()} {record.__dict__}" for record in caplog.records)
    for secret in (*google.issued, "fiktiv-refresh", google.address, world["asa"], SUBJECT):
        assert secret not in logged


async def clear_backoff_via_db(db: Database, world: dict[str, Any], account: str) -> None:
    async with mail_sync_tx(db, world["saga"]) as conn:
        await conn.execute(
            "update gmail_sync_states set retry_after = null where mail_account_id = %s",
            (account,),
        )


async def test_after_the_first_sync_the_compose_dialog_waits_for_a_gmail_send(
    make_app: Callable[..., Any],
    app_conn: AppConnection,
    db: Database,
    settings: Settings,
    world: dict[str, Any],
    google: FakeGoogle,
) -> None:
    url = f"/api/o/{world['slug']}/mail/compose/{world['contact']}"
    async with signed_in(make_app, app_conn, world["saga"]) as (client, _app):
        before = (await client.get(url)).json()["mailbox"]
        account = (await connect(client, world["slug"]))["account"]["id"]
        connected = (await client.get(url)).json()["mailbox"]
        assert (await run(db, settings, world, account)).status == "synced"
        synced = (await client.get(url)).json()["mailbox"]
    assert before["gmail_detects_sent"] is False
    # Not before the first sync worked: until then "Har du skickat mejlet?".
    assert connected["gmail_detects_sent"] is False
    assert synced["gmail_detects_sent"] is True
    # A Gmail mailbox cannot hold drafts: "Från" stays as it was.
    assert (synced["state"], synced["provider"], synced["detects_sent"]) == ("none", None, False)
