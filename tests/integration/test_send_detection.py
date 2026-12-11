"""Send detection (#81) against Postgres with fictional mail: every detection path, one
event per contact however many paths match, the status rule, manual marking without a
mailbox, mail sent directly from Outlook, voiding, the after-commit hook, the lifecycle
job with a fixed clock, and isolation between two organizations."""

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

from crm.core import clock
from crm.core.config import Settings, get_settings
from crm.core.db import Database
from crm.mail import draft_lifecycle, outreach_hooks, send_detection
from crm.mail.fake_provider import FakeMailProvider
from crm.mail.ingest.ingestor import MailMessageIngestor
from crm.mail.outreach_hooks import OutreachEvent
from crm.mail.provider import (
    Address,
    CreatedDraft,
    DraftInput,
    MailboxProfile,
    ProviderContext,
    ProviderMessage,
    ProviderTokenSet,
)
from crm.mail.repo import accounts, credentials, links
from crm.mail.scopes import MICROSOFT_MAIL_SCOPES
from crm.mail.sync.ingest_port import SyncAccount, SyncLink
from crm.main import create_app
from crm.security.csrf import CSRF_HEADER
from crm.security.keyring import keyring_from_settings
from crm.tenant.tx import system_tx

from .conftest import AppConnection, HarnessDatabase
from .tenancy import add_member, create_org, create_user, in_context, sign_in

pytestmark = pytest.mark.integration

NOW = datetime.now(UTC).replace(microsecond=0)
SUBJECT = "Sponsring 2027"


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
def heard() -> AsyncIterator[list[OutreachEvent]]:
    """Every event the after-commit hook delivered."""
    events: list[OutreachEvent] = []

    async def listen(event: OutreachEvent) -> None:
        events.append(event)

    outreach_hooks.on_outreach_event(listen)
    yield events
    outreach_hooks.unsubscribe(listen)


async def _one(conn: AppConnection, query: str, params: tuple[Any, ...]) -> Any:
    cur = await conn.execute(query.encode(), params)
    row = await cur.fetchone()
    assert row is not None
    return row["id"]


async def _contact(
    owner: AppConnection, org: uuid.UUID, first: str, address: str, status: str = "not_contacted"
) -> uuid.UUID:
    async with in_context(owner, org_id=org):
        person = await _one(
            owner,
            "insert into people (organization_id, first_name, last_name, outreach_status)"
            " values (%s, %s, 'Bok', %s) returning id",
            (org, first, status),
        )
        await owner.execute(
            "insert into person_emails (organization_id, person_id, email, is_primary)"
            " values (%s, %s, %s, true)",
            (org, person, address),
        )
    return person


async def _mailbox(
    conn: AppConnection, settings: Settings, user: uuid.UUID, address: str, orgs: list[uuid.UUID]
) -> tuple[SyncAccount, list[SyncLink]]:
    async with in_context(conn, user_id=user):
        account = await accounts.connect_account(
            conn,
            user,
            "microsoft",
            MailboxProfile(provider_account_id=uuid.uuid4().hex, email_address=address),
            MICROSOFT_MAIL_SCOPES,
        )
        await credentials.store_tokens(
            conn,
            keyring_from_settings(settings),
            user,
            account["id"],
            ProviderTokenSet(
                access_token="fiktiv-access",  # noqa: S106 - fictional
                refresh_token="fiktiv-refresh",  # noqa: S106 - fictional
                expires_at=datetime.now(UTC) + timedelta(hours=1),
                granted_scopes=MICROSOFT_MAIL_SCOPES,
            ),
        )
    found = []
    for org in orgs:
        async with in_context(conn, org_id=org, user_id=user):
            link = await links.create_link(conn, org, user, account["id"])
        found.append(SyncLink(link["id"], org, "done", 90))
    return SyncAccount(account["id"], user), found


@pytest.fixture
async def world(
    owner_conn: AppConnection, app_conn: AppConnection, settings: Settings
) -> dict[str, Any]:
    """Anna has a mailbox linked in A and B; Bo is a member of A without one. Bertil is a
    contact in both organizations, with the same address."""
    tag = uuid.uuid4().hex[:6]
    slug_a, slug_b = f"da-{tag}", f"db-{tag}"
    org_a = await create_org(owner_conn, "Skickat A AB", slug_a)
    org_b = await create_org(owner_conn, "Skickat B AB", slug_b)
    anna, bo = await create_user(owner_conn), await create_user(owner_conn)
    await add_member(owner_conn, org_a, anna)
    await add_member(owner_conn, org_b, anna)
    await add_member(owner_conn, org_a, bo)
    box, sync_links = await _mailbox(
        app_conn, settings, anna, f"anna.{tag}@example.com", [org_a, org_b]
    )
    bertil = f"bertil.{tag}@exempel-grossisten.example"
    cecilia = f"cecilia.{tag}@exempel-grossisten.example"
    return {
        "a": org_a,
        "b": org_b,
        "slug": slug_a,
        "slug_b": slug_b,
        "tag": tag,
        "anna": anna,
        "bo": bo,
        "anna_address": f"anna.{tag}@example.com",
        "box": box,
        "links": sync_links,
        "links_a": [link for link in sync_links if link.organization_id == org_a],
        "bertil": bertil,
        "cecilia": cecilia,
        "contact": await _contact(owner_conn, org_a, "Bertil", bertil),
        "colleague": await _contact(owner_conn, org_a, "Cecilia", cecilia),
        "contact_b": await _contact(owner_conn, org_b, "Bertil", bertil),
    }


async def _draft(
    owner: AppConnection, world: dict[str, Any], org: uuid.UUID | None = None, **columns: Any
) -> uuid.UUID:
    """A prepared email to Bertil, an hour old, in Anna's mailbox unless told otherwise."""
    org = org or world["a"]
    values = {
        "id": uuid.uuid4(),
        "organization_id": org,
        "user_id": world["anna"],
        "mail_account_id": world["box"].mail_account_id,
        "contact_id": world["contact"] if org == world["a"] else world["contact_b"],
        "to_addresses": [world["bertil"]],
        "cc_addresses": [],
        "subject": SUBJECT,
        "body_text": "Hej Bertil!",
        "open_method": "outlook_web",
        "status": "created",
        "provider_message_id": f"draft-{uuid.uuid4().hex[:8]}",
        "internet_message_id": None,
        "created_at": NOW - timedelta(hours=1),
        **columns,
    }
    if values["open_method"] != "outlook_web":
        values["mail_account_id"] = None
        values["provider_message_id"] = None
    names = ", ".join(values)
    marks = ", ".join(["%s"] * len(values))
    async with in_context(owner, org_id=org):
        await owner.execute(
            f"insert into email_drafts ({names}) values ({marks})".encode(),  # noqa: S608
            tuple(values.values()),
        )
    return values["id"]


def sent(world: dict[str, Any], n: str, **fields: Any) -> ProviderMessage:
    """A message in Anna's Sent Items, to Bertil unless told otherwise."""
    values: dict[str, Any] = {
        "provider_message_id": f"pm-{n}",
        "internet_message_id": f"<{n}.{world['tag']}@exempel.example>",
        "conversation_id": f"conv-{n}",
        "is_draft": False,
        "folder_id": "sentitems",
        "subject": SUBJECT,
        "body_preview": "Hej …",
        "from_": Address(world["anna_address"], "Anna"),
        "to": (Address(world["bertil"]),),
        "sent_at": NOW,
        "received_at": NOW,
        **fields,
    }
    return ProviderMessage(**values)


async def _ingest(
    db: Database, world: dict[str, Any], messages: list[ProviderMessage], key: str = "links_a"
) -> None:
    by_id = {m.provider_message_id: m for m in messages}

    async def full(provider_message_id: str) -> ProviderMessage:
        return replace(by_id[provider_message_id], body_text="Hej Bertil!")

    await MailMessageIngestor(db).ingest(world["box"], world[key], messages, full)


async def _row(conn: AppConnection, org: uuid.UUID, table: str, row_id: uuid.UUID) -> dict:
    async with in_context(conn, org_id=org):
        cur = await conn.execute(
            f"select * from {table} where organization_id = %s and id = %s".encode(),  # noqa: S608
            (org, row_id),
        )
        row = await cur.fetchone()
    assert row is not None
    return row


async def _events(conn: AppConnection, org: uuid.UUID) -> list[dict[str, Any]]:
    async with in_context(conn, org_id=org):
        cur = await conn.execute(
            "select * from outreach_events where organization_id = %s order by created_at, id",
            (org,),
        )
        return await cur.fetchall()


# --- paths 2 and 3: Sent Items ------------------------------------------------------------


@pytest.mark.parametrize(
    ("how", "method"),
    [
        ("provider_id", "immutable_id"),
        ("internet_id", "internet_message_id"),
        ("header", "correlation_header"),
        ("subject", "heuristic"),
    ],
)
async def test_a_sent_message_resolves_the_draft_by_each_path(
    db: Database,
    world: dict[str, Any],
    owner_conn: AppConnection,
    heard: list[OutreachEvent],
    how: str,
    method: str,
) -> None:
    draft_id = await _draft(
        owner_conn,
        world,
        provider_message_id="pm-utkast",
        internet_message_id=f"<utkast.{world['tag']}@exempel.example>",
    )
    fields: dict[str, Any] = {}
    # Otherwise a desktop send: the message has a new provider id.
    number = "utkast" if how == "provider_id" else "nytt"
    if how == "internet_id":
        fields["internet_message_id"] = f"<utkast.{world['tag']}@exempel.example>"
    if how == "header":
        fields["headers"] = {"x-algamo-crm-draft-id": str(draft_id).upper()}
    if how == "subject":
        fields["subject"] = "SV: RE:  sponsring 2027 "
    await _ingest(db, world, [sent(world, number, **fields)])

    draft = await _row(owner_conn, world["a"], "email_drafts", draft_id)
    assert (draft["status"], draft["match_method"]) == ("sent", method)
    assert draft["sent_at"] == NOW and draft["sent_message_id"] is not None
    (event,) = await _events(owner_conn, world["a"])
    assert (event["type"], event["channel"], event["source"]) == ("sent", "email", "graph")
    assert (event["contact_id"], event["recipient_role"]) == (world["contact"], "to")
    assert (event["user_id"], event["email_draft_id"]) == (world["anna"], draft_id)
    assert event["email_message_id"] == draft["sent_message_id"]
    assert event["occurred_at"] == NOW and event["subject"] == SUBJECT
    person = await _row(owner_conn, world["a"], "people", world["contact"])
    assert person["outreach_status"] == "contacted" and person["last_contacted_at"] == NOW
    assert [(e.event_id, e.type, e.email_draft_id) for e in heard] == [
        (event["id"], "sent", draft_id)
    ]


async def test_the_heuristic_needs_the_same_member_recipient_subject_and_week(
    db: Database, world: dict[str, Any], owner_conn: AppConnection
) -> None:
    old = await _draft(owner_conn, world, created_at=NOW - timedelta(days=8))
    # Two drafts to Bertil with other subjects: the recipient alone is ambiguous.
    other_subject = await _draft(owner_conn, world, subject="Något annat")
    another_subject = await _draft(owner_conn, world, subject="Ännu något annat")
    later = await _draft(owner_conn, world, created_at=NOW + timedelta(hours=1))
    await _ingest(db, world, [sent(world, "x1")])
    for draft_id in (old, other_subject, another_subject, later):
        assert (await _row(owner_conn, world["a"], "email_drafts", draft_id))["status"] == "created"
    # The message still counts: it was sent directly from Outlook.
    (event,) = await _events(owner_conn, world["a"])
    assert event["email_draft_id"] is None and event["source"] == "graph"

    assert send_detection.normalize_subject(" SV: Re: VB:  Hej   Där ") == "hej där"
    assert send_detection.normalize_subject("Fwd: FW: hej där") == "hej där"
    assert send_detection.normalize_subject(None) == ""


async def test_an_edited_subject_is_found_by_the_recipient_when_one_draft_waits(
    db: Database, world: dict[str, Any], owner_conn: AppConnection
) -> None:
    """mailto or .eml opened in Outlook, subject rewritten before pressing Send."""
    draft_id = await _draft(owner_conn, world, open_method="mailto")
    await _ingest(db, world, [sent(world, "edit1", subject="Hej Bertil, en fråga")])
    draft = await _row(owner_conn, world["a"], "email_drafts", draft_id)
    assert (draft["status"], draft["match_method"]) == ("sent", "heuristic_recipient")
    (event,) = await _events(owner_conn, world["a"])
    assert event["email_draft_id"] == draft_id


async def test_the_recipient_alone_only_counts_within_two_days(
    db: Database, world: dict[str, Any], owner_conn: AppConnection
) -> None:
    draft_id = await _draft(owner_conn, world, created_at=NOW - timedelta(days=3))
    await _ingest(db, world, [sent(world, "edit2", subject="Något helt annat")])
    assert (await _row(owner_conn, world["a"], "email_drafts", draft_id))["status"] == "created"
    # Still a direct send from Outlook.
    (event,) = await _events(owner_conn, world["a"])
    assert event["email_draft_id"] is None


async def test_a_fallback_draft_without_a_mailbox_id_is_found_by_the_heuristic(
    db: Database, world: dict[str, Any], owner_conn: AppConnection
) -> None:
    draft_id = await _draft(owner_conn, world, open_method="eml")
    await _ingest(db, world, [sent(world, "eml1")])
    draft = await _row(owner_conn, world["a"], "email_drafts", draft_id)
    assert (draft["status"], draft["match_method"]) == ("sent", "heuristic")


async def test_several_paths_give_one_event_per_contact(
    db: Database,
    settings: Settings,
    world: dict[str, Any],
    owner_conn: AppConnection,
    app_conn: AppConnection,
    heard: list[OutreachEvent],
) -> None:
    draft_id = await _draft(
        owner_conn, world, provider_message_id="pm-dubbel", cc_addresses=[world["cecilia"]]
    )
    message = sent(world, "dubbel", cc=(Address(world["cecilia"]),))
    await _ingest(db, world, [message])
    # The same page again, the immutable-id check, and a manual mark on top.
    await _ingest(db, world, [message])
    fake = FakeMailProvider([])
    await send_detection.check_created_drafts(
        db, settings, fake, world["box"].mail_account_id, world["anna"]
    )
    async with in_context(app_conn, org_id=world["a"], user_id=world["anna"]):
        cur = await app_conn.execute("select * from email_drafts where id = %s", (draft_id,))
        current = await cur.fetchone()
        await send_detection.mark_draft_sent(
            app_conn,
            world["a"],
            current,
            sent_at=NOW,
            match_method="manual",
            source="manual",
            actor_user_id=world["anna"],
        )
    events = await _events(owner_conn, world["a"])
    assert sorted((e["contact_id"], e["recipient_role"]) for e in events) == sorted(
        [(world["contact"], "to"), (world["colleague"], "cc")]
    )
    assert len(heard) == 2
    # A Cc is recorded, but only the recipient becomes contacted.
    assert (await _row(owner_conn, world["a"], "people", world["contact"]))[
        "outreach_status"
    ] == "contacted"
    cc = await _row(owner_conn, world["a"], "people", world["colleague"])
    assert cc["outreach_status"] == "not_contacted" and cc["last_contacted_at"] is None


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("not_contacted", "contacted"),
        ("contacted", "contacted"),
        ("replied", "replied"),
        ("meeting_booked", "meeting_booked"),
        ("customer", "customer"),
    ],
)
async def test_only_ej_kontaktad_becomes_kontaktad(
    db: Database, world: dict[str, Any], owner_conn: AppConnection, before: str, after: str
) -> None:
    async with in_context(owner_conn, org_id=world["a"]):
        await owner_conn.execute(
            "update people set outreach_status = %s where id = %s", (before, world["contact"])
        )
    await _draft(owner_conn, world, provider_message_id="pm-status")
    await _ingest(db, world, [sent(world, "status")])
    person = await _row(owner_conn, world["a"], "people", world["contact"])
    assert person["outreach_status"] == after
    assert person["last_contacted_at"] == NOW
    async with in_context(owner_conn, org_id=world["a"]):
        cur = await owner_conn.execute(
            "select old_value, new_value, actor_user_id, source from record_events"
            " where entity_type = 'person' and entity_id = %s and field = 'outreach_status'"
            " and action = 'updated' and source = 'email-sync'",
            (world["contact"],),
        )
        changes = await cur.fetchall()
    if before == after:
        assert changes == []
    else:
        # History: the sending member, via the mailbox sync.
        assert changes == [
            {
                "old_value": before,
                "new_value": after,
                "actor_user_id": world["anna"],
                "source": "email-sync",
            }
        ]


# --- mail sent directly from Outlook ------------------------------------------------------


async def test_a_direct_send_counts_unless_the_organization_turned_it_off(
    db: Database, world: dict[str, Any], owner_conn: AppConnection
) -> None:
    await _ingest(db, world, [sent(world, "direkt1", cc=(Address(world["cecilia"]),))])
    events = await _events(owner_conn, world["a"])
    assert sorted((e["contact_id"], e["recipient_role"]) for e in events) == sorted(
        [(world["contact"], "to"), (world["colleague"], "cc")]
    )
    assert {e["email_draft_id"] for e in events} == {None}
    assert {e["external_ref"] for e in events} == {f"<direkt1.{world['tag']}@exempel.example>"}
    assert (await _row(owner_conn, world["a"], "people", world["contact"]))[
        "outreach_status"
    ] == "contacted"

    async with in_context(owner_conn, org_id=world["a"]):
        await owner_conn.execute(
            "update organizations set settings = jsonb_set(coalesce(settings, '{}'::jsonb),"
            " '{mail}', '{\"count_direct_outlook_sends\": false}'::jsonb) where id = %s",
            (world["a"],),
        )
        await owner_conn.execute(
            "update people set outreach_status = 'not_contacted', last_contacted_at = null"
            " where id = %s",
            (world["contact"],),
        )
    await _ingest(db, world, [sent(world, "direkt2")])
    assert len(await _events(owner_conn, world["a"])) == 2
    assert (await _row(owner_conn, world["a"], "people", world["contact"]))[
        "outreach_status"
    ] == "not_contacted"
    # A draft is still detected with the setting off.
    draft_id = await _draft(owner_conn, world, provider_message_id="pm-direkt3")
    await _ingest(db, world, [sent(world, "direkt3")])
    assert (await _row(owner_conn, world["a"], "email_drafts", draft_id))["status"] == "sent"


async def test_an_inbound_message_is_not_a_send(
    db: Database, world: dict[str, Any], owner_conn: AppConnection
) -> None:
    await _draft(owner_conn, world)
    inbound = sent(
        world,
        "in1",
        folder_id="inbox",
        from_=Address(world["bertil"]),
        to=(Address(world["anna_address"]),),
    )
    await _ingest(db, world, [inbound])
    # Reply detection (#82) records it as received mail; it is never a send.
    assert [e["type"] for e in await _events(owner_conn, world["a"])] == ["received"]


# --- path 1: the provider's answer --------------------------------------------------------


async def test_the_immutable_id_check_marks_sent_and_only_notes_a_404(
    db: Database,
    settings: Settings,
    world: dict[str, Any],
    owner_conn: AppConnection,
    heard: list[OutreachEvent],
) -> None:
    fake = FakeMailProvider([])
    ctx = ProviderContext(str(world["box"].mail_account_id), "fiktiv-access")
    made = [
        await fake.create_draft(
            ctx, DraftInput(to=(), subject=SUBJECT, body_html="", body_text="Hej")
        )
        for _ in range(2)
    ]
    sent_draft = await _draft(owner_conn, world, provider_message_id=made[0].provider_message_id)
    waiting = await _draft(owner_conn, world, provider_message_id=made[1].provider_message_id)
    gone = await _draft(owner_conn, world, provider_message_id="finns-inte", subject="Offert 2027")
    fallback = await _draft(owner_conn, world, open_method="mailto")
    fake.mark_draft_as_sent_by_user(made[0].provider_message_id)
    assert await fake.get_draft_status(ctx, CreatedDraft("finns-inte")) == "not_found"

    with clock.freeze(NOW):
        counts = await send_detection.check_created_drafts(
            db, settings, fake, world["box"].mail_account_id, world["anna"]
        )
    assert counts == {"checked": 3, "sent": 1, "not_found": 1}
    draft = await _row(owner_conn, world["a"], "email_drafts", sent_draft)
    assert (draft["status"], draft["match_method"], draft["sent_at"]) == (
        "sent",
        "immutable_id",
        NOW,
    )
    assert (await _row(owner_conn, world["a"], "email_drafts", waiting))["status"] == "created"
    missing = await _row(owner_conn, world["a"], "email_drafts", gone)
    assert (missing["status"], missing["status_reason"]) == ("created", "not_found")
    assert (await _row(owner_conn, world["a"], "email_drafts", fallback))["status"] == "created"
    assert [e.email_draft_id for e in heard] == [sent_draft]

    # A 404 after a desktop send, and then the Sent Items match succeeds.
    await _ingest(db, world, [sent(world, "skrivbord", subject="RE: Offert 2027")])
    found = await _row(owner_conn, world["a"], "email_drafts", gone)
    assert found["status"] == "sent" and found["status_reason"] is None
    assert found["match_method"] == "heuristic"


# --- the after-commit hook ----------------------------------------------------------------


async def test_the_hook_is_not_called_for_a_transaction_that_rolled_back(
    world: dict[str, Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
    heard: list[OutreachEvent],
) -> None:
    draft_id = await _draft(owner_conn, world)

    class Abort(Exception):
        pass

    with pytest.raises(Abort):
        async with (
            outreach_hooks.after_commit(),
            in_context(app_conn, org_id=world["a"], user_id=world["anna"]),
        ):
            cur = await app_conn.execute("select * from email_drafts where id = %s", (draft_id,))
            await send_detection.mark_draft_sent(
                app_conn,
                world["a"],
                await cur.fetchone(),
                sent_at=NOW,
                match_method="manual",
                source="manual",
                actor_user_id=world["anna"],
            )
            raise Abort
    assert heard == []
    assert await _events(owner_conn, world["a"]) == []
    assert (await _row(owner_conn, world["a"], "email_drafts", draft_id))["status"] == "created"


async def test_a_failing_subscriber_does_not_break_the_others() -> None:
    seen: list[str] = []

    async def broken(event: OutreachEvent) -> None:
        raise RuntimeError("fel i en prenumerant")

    async def fine(event: OutreachEvent) -> None:
        seen.append(event.type)

    outreach_hooks.on_outreach_event(broken)
    outreach_hooks.on_outreach_event(fine)
    try:
        async with outreach_hooks.after_commit():
            outreach_hooks.queue(
                OutreachEvent(uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), "sent", "manual", NOW)
            )
            assert seen == []
    finally:
        outreach_hooks.unsubscribe(broken)
        outreach_hooks.unsubscribe(fine)
    assert seen == ["sent"]


# --- path 4 and void: the API -------------------------------------------------------------


@asynccontextmanager
async def signed_in(app_conn: AppConnection, user: uuid.UUID) -> AsyncIterator[httpx.AsyncClient]:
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


async def test_a_member_without_a_mailbox_marks_a_draft_as_sent_and_can_undo_it(
    settings: Settings,
    world: dict[str, Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
    heard: list[OutreachEvent],
) -> None:
    draft_id = await _draft(owner_conn, world, open_method="clipboard", user_id=world["bo"])
    base = f"/api/o/{world['slug']}"
    yesterday = (NOW - timedelta(minutes=30)).isoformat()
    async with signed_in(app_conn, world["bo"]) as client:
        future = await client.post(
            f"{base}/mail/drafts/{draft_id}/mark-sent",
            json={"sent_at": (NOW + timedelta(days=2)).isoformat()},
        )
        marked = await client.post(
            f"{base}/mail/drafts/{draft_id}/mark-sent", json={"sent_at": yesterday}
        )
        again = await client.post(f"{base}/mail/drafts/{draft_id}/mark-sent")
        (event,) = await _events(owner_conn, world["a"])
        voided = await client.post(
            f"{base}/outreach-events/{event['id']}/void", json={"reason": "Fel kontakt"}
        )
        twice = await client.post(f"{base}/outreach-events/{event['id']}/void")
        missing = await client.post(f"{base}/outreach-events/{uuid.uuid4()}/void")
    assert future.status_code == 422
    assert marked.status_code == 200, marked.text
    assert marked.json()["draft"]["status"] == "sent"
    assert marked.json()["draft"]["match_method"] == "manual"
    assert (
        again.status_code == 200
        and again.json()["draft"]["sent_at"] == marked.json()["draft"]["sent_at"]
    )
    assert (event["source"], event["recipient_role"], event["user_id"]) == (
        "manual",
        "to",
        world["bo"],
    )
    assert event["occurred_at"] == NOW - timedelta(minutes=30)
    assert len(heard) == 1
    person = await _row(owner_conn, world["a"], "people", world["contact"])
    assert person["outreach_status"] == "contacted"
    assert person["last_contacted_at"] == NOW - timedelta(minutes=30)

    assert voided.status_code == 200, voided.text
    assert twice.status_code == 200 and missing.status_code == 404
    after = await _row(owner_conn, world["a"], "outreach_events", event["id"])
    assert after["voided_at"] is not None and after["voided_by_user_id"] == world["bo"]
    assert after["void_reason"] == "Fel kontakt"
    # The status is not changed back.
    assert (await _row(owner_conn, world["a"], "people", world["contact"]))[
        "outreach_status"
    ] == "contacted"
    async with in_context(owner_conn, org_id=world["a"]):
        cur = await owner_conn.execute(
            "select field, actor_user_id from record_events where entity_type = 'person'"
            " and entity_id = %s and field = 'outreach_status' and action = 'updated'",
            (world["contact"],),
        )
        assert await cur.fetchall() == [{"field": "outreach_status", "actor_user_id": world["bo"]}]
        cur = await owner_conn.execute(
            "select field from record_events where entity_type = 'outreach_event'"
            " and entity_id = %s and action = 'updated'",
            (event["id"],),
        )
        assert "voided_at" in {row["field"] for row in await cur.fetchall()}
        cur = await owner_conn.execute(
            "select action, actor_user_id, metadata from audit_log where action in"
            " ('email_draft.marked_sent', 'outreach_event.voided') order by occurred_at"
        )
        audits = await cur.fetchall()
    assert [a["action"] for a in audits] == ["email_draft.marked_sent", "outreach_event.voided"]
    assert {a["actor_user_id"] for a in audits} == {world["bo"]}
    assert audits[1]["metadata"] == {"contact_id": str(world["contact"]), "reason": "Fel kontakt"}


async def test_an_event_found_by_mailbox_sync_cannot_be_undone(
    db: Database,
    settings: Settings,
    world: dict[str, Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
) -> None:
    await _ingest(db, world, [sent(world, "fakta")])
    (event,) = await _events(owner_conn, world["a"])
    async with signed_in(app_conn, world["anna"]) as client:
        response = await client.post(f"/api/o/{world['slug']}/outreach-events/{event['id']}/void")
    assert response.status_code == 409 and response.json()["error"]["code"] == "not_voidable"
    assert (await _row(owner_conn, world["a"], "outreach_events", event["id"]))["voided_at"] is None


# --- isolation ----------------------------------------------------------------------------


async def test_a_message_stored_for_one_organization_never_resolves_anothers_draft(
    db: Database,
    settings: Settings,
    world: dict[str, Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
) -> None:
    # The same mailbox feeds A and B, and both have a draft to the same address with the
    # same subject. B's draft even carries the provider id of the message.
    draft_a = await _draft(owner_conn, world, provider_message_id="annat-id")
    draft_b = await _draft(owner_conn, world, org=world["b"], provider_message_id="pm-iso")
    await _ingest(db, world, [sent(world, "iso")])  # stored for A only (links_a)
    assert (await _row(owner_conn, world["a"], "email_drafts", draft_a))["status"] == "sent"
    assert (await _row(owner_conn, world["b"], "email_drafts", draft_b))["status"] == "created"
    assert await _events(owner_conn, world["b"]) == []
    assert (await _row(owner_conn, world["b"], "people", world["contact_b"]))[
        "outreach_status"
    ] == "not_contacted"
    (event_a,) = await _events(owner_conn, world["a"])
    assert event_a["contact_id"] == world["contact"]

    # Bo is only a member of A: B's draft and A's event do not exist for the other side.
    base_b = f"/api/o/{world['slug_b']}"
    async with signed_in(app_conn, world["bo"]) as client:
        own_org_foreign_draft = await client.post(
            f"/api/o/{world['slug']}/mail/drafts/{draft_b}/mark-sent"
        )
        not_a_member = await client.post(f"{base_b}/mail/drafts/{draft_b}/mark-sent")
    async with signed_in(app_conn, world["anna"]) as client:
        foreign_event = await client.post(f"{base_b}/outreach-events/{event_a['id']}/void")
    assert own_org_foreign_draft.status_code == 404
    assert not_a_member.status_code in (403, 404)
    assert foreign_event.status_code == 404
    assert (await _row(owner_conn, world["b"], "email_drafts", draft_b))["status"] == "created"


# --- lifecycle ----------------------------------------------------------------------------


async def test_the_lifecycle_job_closes_drafts_nobody_sent(
    db: Database, world: dict[str, Any], owner_conn: AppConnection, app_conn: AppConnection
) -> None:
    def age(days: int) -> datetime:
        return NOW - timedelta(days=days)

    fresh = await _draft(owner_conn, world, created_at=age(1))
    gone_recently = await _draft(owner_conn, world, created_at=age(13), status_reason="not_found")
    gone = await _draft(owner_conn, world, created_at=age(15), status_reason="not_found")
    old = await _draft(owner_conn, world, created_at=age(31))
    old_fallback = await _draft(owner_conn, world, created_at=age(31), open_method="eml")
    almost = await _draft(owner_conn, world, created_at=age(29))
    already_sent = await _draft(owner_conn, world, created_at=age(40), status="sent")
    in_b = await _draft(owner_conn, world, org=world["b"], created_at=age(2))

    # The sweep covers every organization in the shared test database, so other tests' drafts
    # can add to its totals: the exact outcome is asserted per draft below.
    with clock.freeze(NOW):
        totals = await draft_lifecycle.run_sweep(db)
    assert totals["organizations"] >= 2
    assert totals["deleted"] >= 1 and totals["abandoned"] >= 2

    async def status(draft_id: uuid.UUID, org: uuid.UUID | None = None) -> str:
        return (await _row(owner_conn, org or world["a"], "email_drafts", draft_id))["status"]

    assert await status(fresh) == "created" and await status(gone_recently) == "created"
    assert await status(almost) == "created" and await status(already_sent) == "sent"
    assert await status(gone) == "deleted"
    assert await status(old) == "abandoned" and await status(old_fallback) == "abandoned"
    # History by the system, and nothing was deleted.
    async with in_context(owner_conn, org_id=world["a"]):
        cur = await owner_conn.execute(
            "select old_value, new_value, actor_type, actor_user_id from record_events"
            " where entity_type = 'email_draft' and entity_id = %s and field = 'status'",
            (gone,),
        )
        assert await cur.fetchall() == [
            {
                "old_value": "created",
                "new_value": "deleted",
                "actor_type": "system",
                "actor_user_id": None,
            }
        ]

    # The mailbox stops being used in A: its drafts there become unknown, B's stay.
    async with in_context(app_conn, org_id=world["a"], user_id=world["anna"]):
        await app_conn.execute(
            "update mail_account_org_links set status = 'removed', deleted_at = now()"
            " where organization_id = %s and user_id = %s",
            (world["a"], world["anna"]),
        )
    with clock.freeze(NOW):
        totals = await draft_lifecycle.run_sweep(db)
    assert totals["unknown"] >= 3
    for draft in (fresh, gone_recently, almost):
        unknown = await _row(owner_conn, world["a"], "email_drafts", draft)
        assert (unknown["status"], unknown["status_reason"]) == ("unknown", "mailbox_disconnected")
    assert await status(old) == "abandoned" and await status(already_sent) == "sent"
    assert await status(in_b, world["b"]) == "created"
    # A second run changes nothing more in either organization.
    for org in (world["a"], world["b"]):
        async with system_tx(db, org, source="email-sync") as conn:
            again = await draft_lifecycle.sweep_org(conn, org, NOW)
        assert (again["deleted"], again["abandoned"], again["unknown"]) == (0, 0, 0)


def test_the_lifecycle_job_is_registered() -> None:
    from crm.worker.jobs import JOB_MODULES, mail_draft_lifecycle

    assert mail_draft_lifecycle in JOB_MODULES
    assert [job.name for job in mail_draft_lifecycle.cron_jobs] == ["cron:mail_draft_lifecycle"]


# --- the follow-up a draft was prepared for (#89) -------------------------------------------


async def _follow_ups(conn: AppConnection, org: uuid.UUID) -> list[dict[str, Any]]:
    async with in_context(conn, org_id=org):
        cur = await conn.execute(
            "select * from follow_ups where organization_id = %s"
            " order by attempt_number nulls first, created_at",
            (org,),
        )
        return await cur.fetchall()


async def test_a_sent_draft_fulfils_its_follow_up_and_schedules_the_next_attempt(
    db: Database, world: dict[str, Any], owner_conn: AppConnection
) -> None:
    await _draft(owner_conn, world, provider_message_id="pm-forsta")
    await _ingest(db, world, [sent(world, "forsta", sent_at=NOW - timedelta(days=7))])
    (first,) = await _follow_ups(owner_conn, world["a"])
    assert (first["kind"], first["attempt_number"], first["status"]) == ("no_reply", 1, "open")

    # The queue's "Öppna utkast" (#92) prepares the next email for that follow-up.
    second_draft = await _draft(
        owner_conn, world, provider_message_id="pm-andra", follow_up_id=first["id"]
    )
    await _ingest(db, world, [sent(world, "andra")])

    done, following = await _follow_ups(owner_conn, world["a"])
    assert (done["id"], done["status"], done["resolution"]) == (first["id"], "done", "sent")
    assert (following["attempt_number"], following["status"]) == (2, "open")
    event = next(
        e for e in await _events(owner_conn, world["a"]) if e["email_draft_id"] == second_draft
    )
    assert event["fulfilled_follow_up_id"] == first["id"]
    assert following["trigger_event_id"] == event["id"]


async def test_a_sent_draft_also_closes_the_manual_follow_up_it_was_prepared_for(
    db: Database, world: dict[str, Any], owner_conn: AppConnection
) -> None:
    async with in_context(owner_conn, org_id=world["a"]):
        cur = await owner_conn.execute(
            "insert into follow_ups (organization_id, contact_id, owner_user_id, kind,"
            " due_date, original_due_date, status) values (%s, %s, %s, 'manual',"
            " current_date, current_date, 'open') returning id",
            (world["a"], world["contact"], world["anna"]),
        )
        manual = (await cur.fetchone())["id"]
    await _draft(owner_conn, world, provider_message_id="pm-manuell", follow_up_id=manual)
    await _ingest(db, world, [sent(world, "manuell")])

    by_kind = {f["kind"]: f for f in await _follow_ups(owner_conn, world["a"])}
    assert (by_kind["manual"]["status"], by_kind["manual"]["resolution"]) == ("done", "sent")
    assert (by_kind["no_reply"]["attempt_number"], by_kind["no_reply"]["status"]) == (1, "open")


# --- "Informerad om behandlingen" (#112) --------------------------------------------------


@pytest.mark.parametrize(("link_kept", "informed"), [(True, True), (False, False)])
async def test_a_sent_draft_with_the_privacy_link_marks_the_contact_informed(
    db: Database,
    world: dict[str, Any],
    owner_conn: AppConnection,
    link_kept: bool,
    informed: bool,
) -> None:
    url = "https://skickat-a.example/integritet"
    async with in_context(owner_conn, org_id=world["a"]):
        await owner_conn.execute(
            "update organizations set settings = jsonb_build_object("
            "'privacy', jsonb_build_object('privacy_notice_url', %s::text)) where id = %s",
            (url, world["a"]),
        )
    draft_id = await _draft(owner_conn, world, provider_message_id="pm-utkast")
    body = f"Hej Bertil!\n\nSå behandlar vi personuppgifter: {url}" if link_kept else "Hej!"
    message = sent(world, "utkast")
    by_id = {message.provider_message_id: message}

    async def full(provider_message_id: str) -> ProviderMessage:
        return replace(by_id[provider_message_id], body_text=body)

    await MailMessageIngestor(db).ingest(world["box"], world["links_a"], [message], full)

    assert (await _row(owner_conn, world["a"], "email_drafts", draft_id))["status"] == "sent"
    person = await _row(owner_conn, world["a"], "people", world["contact"])
    assert (person["privacy_info_provided_at"] == NOW) is informed
    if not informed:
        assert person["privacy_info_provided_at"] is None
