"""Reply detection (#82) against Postgres with fictional mail: a reply after outreach, a
reply in a colleague's mailbox, a colleague or an unknown address answering in the thread,
auto-replies and bounces that never count, a status that is already further along, a
backfill of old replies, re-ingestion, and isolation between two organizations."""

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from crm.core.config import get_settings
from crm.core.db import Database
from crm.mail import outreach_hooks
from crm.mail.ingest.ingestor import MailMessageIngestor
from crm.mail.outreach_hooks import OutreachEvent
from crm.mail.provider import Address, MailboxProfile, ProviderMessage
from crm.mail.repo import accounts, links
from crm.mail.scopes import MICROSOFT_MAIL_SCOPES
from crm.mail.sync.ingest_port import SyncAccount, SyncLink
from crm.main import create_app
from crm.security.csrf import CSRF_HEADER

from .conftest import AppConnection, HarnessDatabase
from .tenancy import add_member, create_org, create_user, in_context, sign_in

pytestmark = pytest.mark.integration

NOW = datetime.now(UTC).replace(microsecond=0)
SUBJECT = "Sponsring 2027"


@pytest.fixture
async def db(test_database: HarnessDatabase, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Any]:
    monkeypatch.setenv("DATABASE_URL", test_database.app_url)
    get_settings.cache_clear()
    database = Database(test_database.app_url, max_size=4)
    await database.open()
    try:
        yield database
    finally:
        await database.close()


@pytest.fixture
def heard() -> AsyncIterator[list[OutreachEvent]]:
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
    owner: AppConnection,
    org: uuid.UUID,
    first: str,
    address: str,
    company: uuid.UUID | None = None,
    status: str = "contacted",
) -> uuid.UUID:
    async with in_context(owner, org_id=org):
        person = await _one(
            owner,
            "insert into people (organization_id, first_name, last_name, company_id,"
            " outreach_status) values (%s, %s, 'Bok', %s, %s) returning id",
            (org, first, company, status),
        )
        await owner.execute(
            "insert into person_emails (organization_id, person_id, email, is_primary)"
            " values (%s, %s, %s, true)",
            (org, person, address),
        )
    return person


async def _mailbox(
    conn: AppConnection, user: uuid.UUID, address: str, orgs: list[uuid.UUID]
) -> tuple[SyncAccount, list[SyncLink]]:
    async with in_context(conn, user_id=user):
        account = await accounts.connect_account(
            conn,
            user,
            "microsoft",
            MailboxProfile(provider_account_id=uuid.uuid4().hex, email_address=address),
            MICROSOFT_MAIL_SCOPES,
        )
    found = []
    for org in orgs:
        async with in_context(conn, org_id=org, user_id=user):
            link = await links.create_link(conn, org, user, account["id"])
        found.append(SyncLink(link["id"], org, "done", 90))
    return SyncAccount(account["id"], user), found


@pytest.fixture
async def world(owner_conn: AppConnection, app_conn: AppConnection) -> dict[str, Any]:
    """Anna's mailbox feeds A and B, Bo's feeds A. Bertil and his colleague Cecilia work
    at the same company in A; Bertil is also a contact in B, with the same address."""
    tag = uuid.uuid4().hex[:6]
    slug_a, slug_b = f"ra-{tag}", f"rb-{tag}"
    org_a = await create_org(owner_conn, "Svar A AB", slug_a)
    org_b = await create_org(owner_conn, "Svar B AB", slug_b)
    anna, bo = await create_user(owner_conn), await create_user(owner_conn)
    await add_member(owner_conn, org_a, anna)
    await add_member(owner_conn, org_b, anna)
    await add_member(owner_conn, org_a, bo)
    anna_box, anna_links = await _mailbox(app_conn, anna, f"anna.{tag}@example.com", [org_a, org_b])
    bo_box, bo_links = await _mailbox(app_conn, bo, f"bo.{tag}@example.com", [org_a])
    async with in_context(owner_conn, org_id=org_a):
        company = await _one(
            owner_conn,
            "insert into companies (organization_id, name, status)"
            " values (%s, 'Exempel Grossisten AB', 'lead') returning id",
            (org_a,),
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
        "bo_address": f"bo.{tag}@example.com",
        "anna_box": anna_box,
        "anna_a": [link for link in anna_links if link.organization_id == org_a],
        "anna_b": [link for link in anna_links if link.organization_id == org_b],
        "bo_box": bo_box,
        "bo_a": bo_links,
        "bertil": bertil,
        "cecilia": cecilia,
        "contact": await _contact(owner_conn, org_a, "Bertil", bertil, company),
        "colleague": await _contact(owner_conn, org_a, "Cecilia", cecilia, company),
        "contact_b": await _contact(owner_conn, org_b, "Bertil", bertil),
    }


def mail(world: dict[str, Any], n: str, **fields: Any) -> ProviderMessage:
    """A message from Bertil in Anna's inbox, in the outreach's conversation."""
    values: dict[str, Any] = {
        "provider_message_id": f"pm-{n}",
        "internet_message_id": f"<{n}.{world['tag']}@exempel.example>",
        "conversation_id": "conv-utskick",
        "is_draft": False,
        "folder_id": "inbox",
        "subject": f"SV: {SUBJECT}",
        "body_preview": "Hej, det låter bra!",
        "from_": Address(world["bertil"], "Bertil Bok"),
        "to": (Address(world["anna_address"]),),
        "sent_at": NOW,
        "received_at": NOW,
        **fields,
    }
    return ProviderMessage(**values)


def outreach(world: dict[str, Any], n: str = "ut", **fields: Any) -> ProviderMessage:
    """Anna's outreach to Bertil, an hour ago, in Sent Items."""
    values = {
        "folder_id": "sentitems",
        "subject": SUBJECT,
        "from_": Address(world["anna_address"], "Anna"),
        "to": (Address(world["bertil"]),),
        "sent_at": NOW - timedelta(hours=1),
        "received_at": NOW - timedelta(hours=1),
        **fields,
    }
    return mail(world, n, **values)


async def _ingest(
    db: Database,
    world: dict[str, Any],
    messages: list[ProviderMessage],
    box: str = "anna_box",
    org_links: str = "anna_a",
) -> None:
    by_id = {m.provider_message_id: m for m in messages}

    async def full(provider_message_id: str) -> ProviderMessage:
        return replace(by_id[provider_message_id], body_text="Hej!")

    await MailMessageIngestor(db).ingest(world[box], world[org_links], messages, full)


async def _person(conn: AppConnection, org: uuid.UUID, person: uuid.UUID) -> dict[str, Any]:
    async with in_context(conn, org_id=org):
        cur = await conn.execute(
            "select outreach_status, last_reply_at, last_contacted_at from people where id = %s",
            (person,),
        )
        row = await cur.fetchone()
    assert row is not None
    return row


async def _events(conn: AppConnection, org: uuid.UUID, kind: str | None = None) -> list[dict]:
    async with in_context(conn, org_id=org):
        cur = await conn.execute(
            "select * from outreach_events where organization_id = %s"
            " and (%s::text is null or type = %s) order by occurred_at, created_at, id",
            (org, kind, kind),
        )
        return await cur.fetchall()


async def _status_changes(conn: AppConnection, org: uuid.UUID, person: uuid.UUID) -> list[dict]:
    async with in_context(conn, org_id=org):
        cur = await conn.execute(
            "select old_value, new_value, actor_type, source from record_events"
            " where entity_type = 'person' and entity_id = %s and field = 'outreach_status'"
            " and action = 'updated' and source = 'email-sync' order by occurred_at, id",
            (person,),
        )
        return await cur.fetchall()


async def test_a_reply_after_outreach_gives_har_svarat_an_event_and_a_hook_call(
    db: Database, world: dict[str, Any], owner_conn: AppConnection, heard: list[OutreachEvent]
) -> None:
    await _ingest(db, world, [outreach(world)])
    assert (await _person(owner_conn, world["a"], world["contact"]))["outreach_status"] == (
        "contacted"
    )
    heard.clear()
    await _ingest(db, world, [mail(world, "svar")])

    (event,) = await _events(owner_conn, world["a"], "reply")
    assert (event["contact_id"], event["source"], event["channel"]) == (
        world["contact"],
        "graph",
        "email",
    )
    assert event["occurred_at"] == NOW and event["email_message_id"] is not None
    assert event["thread_key"] == "conv-utskick" and event["user_id"] == world["anna"]
    assert event["recipient_role"] is None
    person = await _person(owner_conn, world["a"], world["contact"])
    assert person["outreach_status"] == "replied" and person["last_reply_at"] == NOW
    # History: the mailbox sync (a system actor), old -> new.
    assert await _status_changes(owner_conn, world["a"], world["contact"]) == [
        {
            "old_value": "contacted",
            "new_value": "replied",
            "actor_type": "system",
            "source": "email-sync",
        }
    ]
    assert [(e.type, e.contact_id, e.event_id) for e in heard] == [
        ("reply", world["contact"], event["id"])
    ]


async def test_re_ingesting_the_same_message_records_nothing_new(
    db: Database, world: dict[str, Any], owner_conn: AppConnection, heard: list[OutreachEvent]
) -> None:
    await _ingest(db, world, [outreach(world)])
    reply = mail(world, "svar")
    await _ingest(db, world, [reply])
    await _ingest(db, world, [reply])
    assert len(await _events(owner_conn, world["a"], "reply")) == 1
    assert [e.type for e in heard] == ["sent", "reply"]


async def test_a_reply_in_another_members_mailbox_counts_once(
    db: Database, world: dict[str, Any], owner_conn: AppConnection
) -> None:
    await _ingest(db, world, [outreach(world)])
    # Bertil answers Bo instead (a new conversation), and Anna is on Cc: both mailboxes
    # see the same message.
    reply = mail(
        world,
        "till-bo",
        conversation_id="conv-ny",
        to=(Address(world["bo_address"]),),
        cc=(Address(world["anna_address"]),),
    )
    await _ingest(db, world, [reply], box="bo_box", org_links="bo_a")
    await _ingest(db, world, [reply])
    (event,) = await _events(owner_conn, world["a"], "reply")
    assert event["contact_id"] == world["contact"] and event["user_id"] == world["bo"]
    assert (await _person(owner_conn, world["a"], world["contact"]))["outreach_status"] == (
        "replied"
    )


async def test_with_the_setting_off_only_an_answer_in_the_thread_counts(
    db: Database, world: dict[str, Any], owner_conn: AppConnection
) -> None:
    """ "Räkna alla senare mejl från kontakten som svar" turned off (#82, #126)."""
    async with in_context(owner_conn, org_id=world["a"]):
        await owner_conn.execute(
            "update organizations set settings = jsonb_set(coalesce(settings, '{}'::jsonb),"
            " '{mail}', '{\"count_any_message_as_reply\": false}'::jsonb) where id = %s",
            (world["a"],),
        )
    await _ingest(db, world, [outreach(world)])
    # Bertil writes about something else, in a conversation of his own: just received.
    await _ingest(db, world, [mail(world, "annat", conversation_id="conv-annat")])
    (received,) = await _events(owner_conn, world["a"], "received")
    assert received["contact_id"] == world["contact"]
    assert await _events(owner_conn, world["a"], "reply") == []
    assert (await _person(owner_conn, world["a"], world["contact"]))["outreach_status"] == (
        "contacted"
    )
    # His answer in the outreach's conversation still counts.
    await _ingest(db, world, [mail(world, "svar", received_at=NOW + timedelta(minutes=5))])
    (reply,) = await _events(owner_conn, world["a"], "reply")
    assert reply["contact_id"] == world["contact"]
    assert (await _person(owner_conn, world["a"], world["contact"]))["outreach_status"] == (
        "replied"
    )


async def test_a_colleague_or_an_unknown_address_answering_in_the_thread_counts_for_the_contact(
    db: Database, world: dict[str, Any], owner_conn: AppConnection
) -> None:
    await _ingest(db, world, [outreach(world)])
    from_colleague = mail(world, "kollega", from_=Address(world["cecilia"], "Cecilia"))
    from_unknown = mail(
        world,
        "okand",
        from_=Address(f"inkop.{world['tag']}@annan-doman.example"),
        received_at=NOW + timedelta(minutes=5),
    )
    await _ingest(db, world, [from_colleague, from_unknown])
    replies = await _events(owner_conn, world["a"], "reply")
    # Both count for Bertil, whom the outreach went to; Cecilia herself was never contacted.
    assert [e["contact_id"] for e in replies] == [world["contact"], world["contact"]]
    assert (await _person(owner_conn, world["a"], world["contact"]))["outreach_status"] == (
        "replied"
    )
    assert (await _person(owner_conn, world["a"], world["colleague"]))["outreach_status"] == (
        "contacted"
    )
    # The same colleague writing in a conversation of her own is just received mail.
    await _ingest(
        db,
        world,
        [mail(world, "eget", from_=Address(world["cecilia"]), conversation_id="conv-eget")],
    )
    (received,) = await _events(owner_conn, world["a"], "received")
    assert received["contact_id"] == world["colleague"]


async def test_mail_from_a_contact_without_earlier_outreach_is_only_received(
    db: Database, world: dict[str, Any], owner_conn: AppConnection, heard: list[OutreachEvent]
) -> None:
    async with in_context(owner_conn, org_id=world["a"]):
        await owner_conn.execute(
            "update people set outreach_status = 'not_contacted' where id = %s",
            (world["contact"],),
        )
    await _ingest(db, world, [mail(world, "forst")])
    (event,) = await _events(owner_conn, world["a"])
    assert event["type"] == "received"
    person = await _person(owner_conn, world["a"], world["contact"])
    assert person["outreach_status"] == "not_contacted" and person["last_reply_at"] is None
    assert [e.type for e in heard] == ["received"]
    # A reply that arrives before the outreach it could answer is not a reply either.
    await _ingest(db, world, [outreach(world, sent_at=NOW + timedelta(hours=1))])
    assert await _events(owner_conn, world["a"], "reply") == []


@pytest.mark.parametrize(
    ("fields", "kind", "flag"),
    [
        (
            {
                "subject": f"Automatiskt svar: {SUBJECT}",
                "headers": {"Auto-Submitted": "auto-replied"},
                "body_preview": "Jag är tillbaka 12 augusti.",
            },
            "auto_reply",
            "is_auto_reply",
        ),
        ({"subject": "Automatic reply: Sponsorship"}, "auto_reply", "is_auto_reply"),
        (
            {
                "subject": f"Det gick inte att leverera: {SUBJECT}",
                "from_": Address("MicrosoftExchange329e71ec88ae4615bbc36ab6ce41109e@example.com"),
                "headers": {"Content-Type": "multipart/report; report-type=delivery-status"},
            },
            "bounce",
            "is_bounce",
        ),
    ],
)
async def test_auto_replies_and_bounces_never_count_as_an_answer(
    db: Database,
    world: dict[str, Any],
    owner_conn: AppConnection,
    heard: list[OutreachEvent],
    fields: dict[str, Any],
    kind: str,
    flag: str,
) -> None:
    await _ingest(db, world, [outreach(world)])
    heard.clear()
    await _ingest(db, world, [mail(world, "auto", **fields)])

    (event,) = await _events(owner_conn, world["a"], kind)
    assert event["contact_id"] == world["contact"]
    assert await _events(owner_conn, world["a"], "reply") == []
    person = await _person(owner_conn, world["a"], world["contact"])
    assert person["outreach_status"] == "contacted" and person["last_reply_at"] is None
    assert [e.type for e in heard] == [kind]
    async with in_context(owner_conn, org_id=world["a"]):
        cur = await owner_conn.execute(
            "select is_auto_reply, is_bounce from email_messages where id = %s",
            (event["email_message_id"],),
        )
        flags = await cur.fetchone()
        # The follow-up the outreach started is still open; the engine noted the signal.
        cur = await owner_conn.execute(
            "select status, last_signal from follow_ups where organization_id = %s"
            " and contact_id = %s",
            (world["a"], world["contact"]),
        )
        follow_ups = await cur.fetchall()
    assert flags == {"is_auto_reply": flag == "is_auto_reply", "is_bounce": flag == "is_bounce"}
    assert all(f["status"] == "open" for f in follow_ups)


@pytest.mark.parametrize("status", ["meeting_booked", "customer", "not_interested", "replied"])
async def test_a_status_that_is_further_along_does_not_change_but_the_event_is_recorded(
    db: Database, world: dict[str, Any], owner_conn: AppConnection, status: str
) -> None:
    await _ingest(db, world, [outreach(world)])
    async with in_context(owner_conn, org_id=world["a"]):
        await owner_conn.execute(
            "update people set outreach_status = %s where id = %s", (status, world["contact"])
        )
    await _ingest(db, world, [mail(world, "svar")])
    assert len(await _events(owner_conn, world["a"], "reply")) == 1
    person = await _person(owner_conn, world["a"], world["contact"])
    assert person["outreach_status"] == status and person["last_reply_at"] == NOW
    assert await _status_changes(owner_conn, world["a"], world["contact"]) == []


async def test_a_backfill_of_five_old_replies_changes_the_status_once(
    db: Database, world: dict[str, Any], owner_conn: AppConnection
) -> None:
    await _ingest(db, world, [outreach(world, sent_at=NOW - timedelta(days=30))])
    old = [mail(world, f"gammal-{n}", received_at=NOW - timedelta(days=20 - n)) for n in range(5)]
    await _ingest(db, world, list(reversed(old)))
    assert len(await _events(owner_conn, world["a"], "reply")) == 5
    assert len(await _status_changes(owner_conn, world["a"], world["contact"])) == 1
    person = await _person(owner_conn, world["a"], world["contact"])
    assert person["outreach_status"] == "replied"
    assert person["last_reply_at"] == NOW - timedelta(days=16)

    # A member sets the status back by hand: more mail in the same exchange does not
    # overwrite it, a reply to a newer outreach does.
    async with in_context(owner_conn, org_id=world["a"]):
        await owner_conn.execute(
            "update people set outreach_status = 'contacted' where id = %s", (world["contact"],)
        )
    await _ingest(db, world, [mail(world, "mer", received_at=NOW - timedelta(days=2))])
    assert (await _person(owner_conn, world["a"], world["contact"]))["outreach_status"] == (
        "contacted"
    )
    await _ingest(db, world, [outreach(world, "ut2", sent_at=NOW - timedelta(days=1))])
    await _ingest(db, world, [mail(world, "nytt-svar")])
    assert (await _person(owner_conn, world["a"], world["contact"]))["outreach_status"] == (
        "replied"
    )
    assert len(await _status_changes(owner_conn, world["a"], world["contact"])) == 2


async def test_a_members_own_inbound_mail_is_not_a_reply(
    db: Database, world: dict[str, Any], owner_conn: AppConnection
) -> None:
    await _ingest(db, world, [outreach(world)])
    # Bo answers in the thread, with Bertil on Cc: stored (it involves the contact), but
    # the sender is a member.
    internal = mail(
        world, "intern", from_=Address(world["bo_address"]), cc=(Address(world["bertil"]),)
    )
    await _ingest(db, world, [internal])
    assert [e["type"] for e in await _events(owner_conn, world["a"])] == ["sent"]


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


async def test_the_contact_page_summary_reports_a_bounce_until_the_contact_answers(
    db: Database, world: dict[str, Any], app_conn: AppConnection
) -> None:
    url = f"/api/o/{world['slug']}/people/{world['contact']}/outreach"
    await _ingest(db, world, [outreach(world)])
    bounce = mail(
        world,
        "studs",
        subject=f"Undeliverable: {SUBJECT}",
        from_=Address("postmaster@example.com"),
        received_at=NOW - timedelta(minutes=30),
    )
    async with signed_in(app_conn, world["bo"]) as client:
        before = (await client.get(url)).json()
        await _ingest(db, world, [bounce])
        bounced = (await client.get(url)).json()
        await _ingest(db, world, [mail(world, "svar")])
        answered = (await client.get(url)).json()
        missing = await client.get(f"/api/o/{world['slug']}/people/{uuid.uuid4()}/outreach")
    assert before["bounced"] is False and before["last_bounce_at"] is None
    assert before["last_contacted_at"] is not None
    assert bounced["bounced"] is True and bounced["last_reply_at"] is None
    assert answered["bounced"] is False and answered["last_reply_at"] is not None
    assert answered["last_bounce_at"] == bounced["last_bounce_at"]
    assert missing.status_code == 404


async def test_a_reply_in_one_organization_never_touches_another(
    db: Database, world: dict[str, Any], owner_conn: AppConnection, app_conn: AppConnection
) -> None:
    # Anna's mailbox feeds both organizations, and Bertil is a contact in both. Only A
    # has outreach to him; the reply is stored for both.
    await _ingest(db, world, [outreach(world)])
    async with in_context(owner_conn, org_id=world["b"]):
        await owner_conn.execute(
            "update people set outreach_status = 'contacted' where id = %s", (world["contact_b"],)
        )
    reply = mail(world, "svar")
    await _ingest(db, world, [reply])
    await _ingest(db, world, [reply], org_links="anna_b")

    assert (await _person(owner_conn, world["a"], world["contact"]))["outreach_status"] == (
        "replied"
    )
    # B never wrote to him: for B it is received mail, and the status stays.
    events_b = await _events(owner_conn, world["b"])
    assert [(e["type"], e["contact_id"]) for e in events_b] == [("received", world["contact_b"])]
    in_b = await _person(owner_conn, world["b"], world["contact_b"])
    assert in_b["outreach_status"] == "contacted" and in_b["last_reply_at"] is None
    assert {e["contact_id"] for e in await _events(owner_conn, world["a"])} == {world["contact"]}

    # The summary of another organization's contact does not exist.
    async with signed_in(app_conn, world["bo"]) as client:
        foreign = await client.get(f"/api/o/{world['slug']}/people/{world['contact_b']}/outreach")
    assert foreign.status_code == 404


@pytest.mark.parametrize(("before", "after"), [("contacted", "replied"), ("customer", "customer")])
async def test_a_reply_logged_by_hand_follows_the_same_status_rule(
    db: Database,
    world: dict[str, Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
    before: str,
    after: str,
) -> None:
    """**Logga svar** (#88) for a member without a mailbox: the same rule as a detected reply."""
    async with in_context(owner_conn, org_id=world["a"]):
        await owner_conn.execute(
            "update people set outreach_status = %s where id = %s", (before, world["contact"])
        )
    async with signed_in(app_conn, world["bo"]) as client:
        response = await client.post(
            f"/api/o/{world['slug']}/people/{world['contact']}/reply-log",
            json={"channel": "email"},
        )
        foreign = await client.post(
            f"/api/o/{world['slug']}/people/{world['contact_b']}/reply-log",
            json={"channel": "email"},
        )
    assert response.status_code in (200, 201), response.text
    assert foreign.status_code == 404
    person = await _person(owner_conn, world["a"], world["contact"])
    assert person["outreach_status"] == after and person["last_reply_at"] is not None
    (event,) = await _events(owner_conn, world["a"], "reply")
    assert (event["source"], event["contact_id"]) == ("manual", world["contact"])
    assert (await _person(owner_conn, world["b"], world["contact_b"]))["last_reply_at"] is None


# --- what the follow-up engine makes of it (#89) --------------------------------------------


async def _all_sent_start_follow_ups(owner: AppConnection, org: uuid.UUID) -> None:
    """Mail sent straight from Outlook to a contact starts a sequence too."""
    async with in_context(owner, org_id=org):
        await owner.execute(
            "insert into org_follow_up_settings (id, organization_id, auto_create_for)"
            " values (%s, %s, 'all_sent_to_contacts') on conflict (organization_id)"
            " do update set auto_create_for = 'all_sent_to_contacts'",
            (org, org),
        )


async def _follow_ups(conn: AppConnection, org: uuid.UUID) -> list[dict[str, Any]]:
    async with in_context(conn, org_id=org):
        cur = await conn.execute(
            "select * from follow_ups where organization_id = %s order by created_at, id", (org,)
        )
        return await cur.fetchall()


async def test_mail_sent_outside_the_crm_starts_a_follow_up_only_when_the_org_says_so(
    db: Database, world: dict[str, Any], owner_conn: AppConnection
) -> None:
    await _ingest(db, world, [outreach(world, "ut1")])
    assert await _follow_ups(owner_conn, world["a"]) == []  # default: CRM outreach only

    await _all_sent_start_follow_ups(owner_conn, world["a"])
    await _ingest(db, world, [outreach(world, "ut2", conversation_id="conv-2")])
    (follow_up,) = await _follow_ups(owner_conn, world["a"])
    assert (follow_up["contact_id"], follow_up["status"]) == (world["contact"], "open")
    # Replaying the same delta page changes nothing.
    await _ingest(db, world, [outreach(world, "ut2", conversation_id="conv-2")])
    assert len(await _follow_ups(owner_conn, world["a"])) == 1
    assert len(await _events(owner_conn, world["a"], "sent")) == 2


async def test_a_reply_from_another_address_of_the_contact_closes_the_sequence(
    db: Database, world: dict[str, Any], owner_conn: AppConnection
) -> None:
    await _all_sent_start_follow_ups(owner_conn, world["a"])
    await _ingest(db, world, [outreach(world)])
    private = f"bertil.privat.{world['tag']}@example.com"
    async with in_context(owner_conn, org_id=world["a"]):
        await owner_conn.execute(
            "insert into person_emails (organization_id, person_id, email, is_primary)"
            " values (%s, %s, %s, false)",
            (world["a"], world["contact"], private),
        )
    await _ingest(
        db, world, [mail(world, "privat", from_=Address(private), conversation_id="conv-ny")]
    )
    (follow_up,) = await _follow_ups(owner_conn, world["a"])
    assert (follow_up["status"], follow_up["resolution"]) == ("replied", "replied")


async def test_a_colleague_at_the_company_closes_it_and_a_stranger_on_the_domain_does_not(
    db: Database, world: dict[str, Any], owner_conn: AppConnection
) -> None:
    await _all_sent_start_follow_ups(owner_conn, world["a"])
    await _ingest(db, world, [outreach(world)])
    # Same domain, not a contact of the company, writing in a conversation of its own.
    stranger = f"inkop.{world['tag']}@exempel-grossisten.example"
    await _ingest(
        db, world, [mail(world, "okand", from_=Address(stranger), conversation_id="conv-okand")]
    )
    (follow_up,) = await _follow_ups(owner_conn, world["a"])
    assert follow_up["status"] == "open"
    # Cecilia, linked to the same company, in a conversation of her own: company scope.
    async with in_context(owner_conn, org_id=world["a"]):
        await owner_conn.execute(
            "update people set outreach_status = 'contacted' where id = %s", (world["colleague"],)
        )
    await _ingest(
        db,
        world,
        [
            outreach(
                world,
                "ut-c",
                to=(Address(world["cecilia"]),),
                conversation_id="conv-c",
                sent_at=NOW - timedelta(hours=2),
            )
        ],
    )
    await _ingest(
        db,
        world,
        [mail(world, "cecilia", from_=Address(world["cecilia"]), conversation_id="conv-c")],
    )
    by_contact = {f["contact_id"]: f for f in await _follow_ups(owner_conn, world["a"])}
    assert by_contact[world["contact"]]["status"] == "replied"
    assert by_contact[world["colleague"]]["status"] == "replied"


@pytest.mark.parametrize(
    ("message_class", "signal"),
    [("IPM.Note.Rules.OofTemplate.Microsoft", "auto_reply"), ("REPORT.IPM.Note.NDR", "bounce")],
)
async def test_the_outlook_message_class_alone_marks_the_follow_up(
    db: Database, world: dict[str, Any], owner_conn: AppConnection, message_class: str, signal: str
) -> None:
    await _all_sent_start_follow_ups(owner_conn, world["a"])
    await _ingest(db, world, [outreach(world)])
    # No headers and an ordinary subject: only the message class tells.
    await _ingest(db, world, [mail(world, "auto", message_class=message_class, headers=None)])
    (follow_up,) = await _follow_ups(owner_conn, world["a"])
    assert (follow_up["status"], follow_up["last_signal"]) == ("open", signal)
    assert await _events(owner_conn, world["a"], "reply") == []


async def test_a_mailbox_linked_to_one_organization_never_starts_follow_ups_in_another(
    db: Database, world: dict[str, Any], owner_conn: AppConnection
) -> None:
    # Bertil is a contact in A and B with the same address; Bo's mailbox is linked to A.
    await _all_sent_start_follow_ups(owner_conn, world["a"])
    await _all_sent_start_follow_ups(owner_conn, world["b"])
    from_bo = outreach(world, "bo-ut", from_=Address(world["bo_address"], "Bo"))
    await _ingest(db, world, [from_bo], box="bo_box", org_links="bo_a")
    await _ingest(
        db,
        world,
        [mail(world, "bo-svar", to=(Address(world["bo_address"]),))],
        box="bo_box",
        org_links="bo_a",
    )

    (in_a,) = await _follow_ups(owner_conn, world["a"])
    assert (in_a["contact_id"], in_a["status"]) == (world["contact"], "replied")
    assert await _follow_ups(owner_conn, world["b"]) == []
    assert await _events(owner_conn, world["b"]) == []
