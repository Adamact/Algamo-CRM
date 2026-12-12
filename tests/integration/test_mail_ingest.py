"""Storing synced email against Postgres (#77), with two organizations: only messages
involving an organization's own contacts or companies are stored, per organization;
nothing at all for unknown senders, internal mail or drafts; conversation continuations
and bounces; one message with two sources for two members; isolation, idempotency,
FORCE RLS and history. All addresses are fictional (example.com / .example / .test)."""

import uuid
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

import psycopg
import pytest

from crm.core.db import Database
from crm.mail.ingest.ingestor import MailMessageIngestor
from crm.mail.provider import Address, MailboxProfile, ProviderMessage
from crm.mail.repo import accounts, links
from crm.mail.scopes import MICROSOFT_MAIL_SCOPES
from crm.mail.sync.ingest_port import SyncAccount, SyncLink

from .conftest import AppConnection, HarnessDatabase
from .tenancy import add_member, create_org, create_user, in_context

pytestmark = pytest.mark.integration

TABLES = ("email_messages", "email_message_sources", "email_participants")


@pytest.fixture
async def db(test_database: HarnessDatabase) -> AsyncIterator[Database]:
    database = Database(test_database.app_url, max_size=4)
    await database.open()
    try:
        yield database
    finally:
        await database.close()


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


async def _contact(
    owner: AppConnection, org: uuid.UUID, emails: list[str], company: uuid.UUID | None = None
) -> uuid.UUID:
    async with in_context(owner, org_id=org):
        cur = await owner.execute(
            "insert into people (organization_id, first_name, last_name, company_id,"
            " outreach_status) values (%s, 'Bertil', 'Bok', %s, 'not_contacted') returning id",
            (org, company),
        )
        person = (await cur.fetchone())["id"]
        for index, email in enumerate(emails):
            await owner.execute(
                "insert into person_emails (organization_id, person_id, email, is_primary)"
                " values (%s, %s, %s, %s)",
                (org, person, email, index == 0),
            )
    return person


async def _company(owner: AppConnection, org: uuid.UUID, domain: str) -> uuid.UUID:
    async with in_context(owner, org_id=org):
        cur = await owner.execute(
            "insert into companies (organization_id, name, status, domain)"
            " values (%s, 'Exempel Grossisten AB', 'lead', %s) returning id",
            (org, domain),
        )
        return (await cur.fetchone())["id"]


@pytest.fixture
async def world(owner_conn: AppConnection, app_conn: AppConnection) -> dict[str, Any]:
    tag = uuid.uuid4().hex[:6]
    org_a = await create_org(owner_conn, "Ingest A AB", f"ia-{tag}")
    org_b = await create_org(owner_conn, "Ingest B AB", f"ib-{tag}")
    anna, bo = await create_user(owner_conn), await create_user(owner_conn)
    for org in (org_a, org_b):
        await add_member(owner_conn, org, anna)
    await add_member(owner_conn, org_a, bo)
    anna_box, anna_links = await _mailbox(app_conn, anna, f"anna.{tag}@example.com", [org_a, org_b])
    bo_box, bo_links = await _mailbox(app_conn, bo, f"bo.{tag}@example.com", [org_a])
    return {
        "a": org_a,
        "b": org_b,
        "anna": anna,
        "anna_address": f"anna.{tag}@example.com",
        "bo_address": f"bo.{tag}@example.com",
        "anna_box": anna_box,
        "anna_links": anna_links,
        "bo_box": bo_box,
        "bo_links": bo_links,
    }


def msg(
    n: str,
    sender: str,
    to: list[str],
    *,
    folder: str = "inbox",
    conversation: str | None = None,
    draft: bool = False,
    internet_id: str | None = "auto",
) -> ProviderMessage:
    return ProviderMessage(
        provider_message_id=f"pm-{n}",
        internet_message_id=f"<{n}@exempel.example>" if internet_id == "auto" else internet_id,
        conversation_id=conversation or f"conv-{n}",
        is_draft=draft,
        folder_id=folder,
        subject=f"Ämne {n}",
        body_preview="Hej …",
        from_=Address(sender, "Avsändare"),
        to=tuple(Address(a) for a in to),
        received_at=datetime(2026, 11, 30, 10, tzinfo=UTC),
        sent_at=datetime(2026, 11, 30, 10, tzinfo=UTC),
    )


class Bodies:
    def __init__(self, messages: list[ProviderMessage]) -> None:
        self.by_id = {m.provider_message_id: m for m in messages}
        self.calls: list[str] = []

    async def __call__(self, provider_message_id: str) -> ProviderMessage:
        self.calls.append(provider_message_id)
        return replace(self.by_id[provider_message_id], body_text="Hej Anna, tack!")


async def _ingest(
    db: Database, account: SyncAccount, sync_links: list[SyncLink], messages: list[ProviderMessage]
) -> Bodies:
    bodies = Bodies(messages)
    await MailMessageIngestor(db).ingest(account, sync_links, messages, bodies)
    return bodies


async def _rows(conn: AppConnection, org: uuid.UUID, table: str) -> list[dict[str, Any]]:
    async with in_context(conn, org_id=org):
        cur = await conn.execute(
            f"select * from {table} where organization_id = %s",  # noqa: S608 - fixed names
            (org,),
        )
        return await cur.fetchall()


async def _counts(conn: AppConnection, org: uuid.UUID) -> dict[str, int]:
    return {table: len(await _rows(conn, org, table)) for table in TABLES}


ZERO = dict.fromkeys(TABLES, 0)


async def test_an_unknown_sender_produces_no_rows_anywhere(
    db: Database, world: dict[str, Any], app_conn: AppConnection
) -> None:
    await _ingest(
        db,
        world["anna_box"],
        world["anna_links"],
        [msg("u1", "okand@exempel.test", [world["anna_address"]])],
    )
    assert await _counts(app_conn, world["a"]) == ZERO
    assert await _counts(app_conn, world["b"]) == ZERO


async def test_internal_mail_and_drafts_are_not_stored(
    db: Database, world: dict[str, Any], app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    await _contact(owner_conn, world["a"], ["bertil.bok@exempel-grossisten.example"])
    bodies = await _ingest(
        db,
        world["anna_box"],
        world["anna_links"],
        [
            msg("i1", world["anna_address"], [world["bo_address"]], folder="sentitems"),
            msg("d1", world["anna_address"], ["bertil.bok@exempel-grossisten.example"], draft=True),
        ],
    )
    assert await _counts(app_conn, world["a"]) == ZERO
    assert bodies.calls == []


async def test_a_message_with_a_contact_is_stored_with_links_and_a_plain_body(
    db: Database, world: dict[str, Any], app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    company = await _company(owner_conn, world["a"], "exempel-grossisten.example")
    bertil = await _contact(
        owner_conn,
        world["a"],
        ["bertil.bok@exempel-grossisten.example", "bertil@privat.test"],
        company,
    )
    await _ingest(
        db,
        world["anna_box"],
        world["anna_links"],
        [
            msg("c1", "Bertil@Privat.test", [world["anna_address"]]),
            msg("c2", "lager@exempel-grossisten.example", [world["anna_address"]]),
        ],
    )
    messages = {m["dedupe_key"]: m for m in await _rows(app_conn, world["a"], "email_messages")}
    assert set(messages) == {"<c1@exempel.example>", "<c2@exempel.example>"}
    first = messages["<c1@exempel.example>"]
    assert first["direction"] == "inbound" and first["body_text"] == "Hej Anna, tack!"
    assert first["from_address"] == "bertil@privat.test"
    participants = await _rows(app_conn, world["a"], "email_participants")
    sender = next(p for p in participants if p["address"] == "bertil@privat.test")
    assert (sender["contact_id"], sender["company_id"], sender["matched_by"]) == (
        bertil,
        company,
        "contact",
    )
    by_domain = next(p for p in participants if p["address"] == "lager@exempel-grossisten.example")
    assert (by_domain["company_id"], by_domain["matched_by"]) == (company, "company_domain")
    me = next(p for p in participants if p["address"] == world["anna_address"])
    assert me["member_user_id"] == world["anna"] and me["contact_id"] is None
    assert await _counts(app_conn, world["b"]) == ZERO


async def test_the_owners_address_forged_into_an_inbox_message_stays_inbound(
    db: Database, world: dict[str, Any], app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    """Anyone can put the member's address in From. Received, it is not the member's own
    mail: as outbound it would show as sent by them and could mark a CRM draft as sent."""
    await _contact(owner_conn, world["a"], ["bertil.bok@exempel-grossisten.example"])
    forged = msg("f1", world["anna_address"], ["bertil.bok@exempel-grossisten.example"])
    filed = msg(
        "f2", world["anna_address"], ["bertil.bok@exempel-grossisten.example"], folder="AAMk-kund"
    )

    await _ingest(db, world["anna_box"], world["anna_links"], [forged, filed])

    stored = {m["dedupe_key"]: m for m in await _rows(app_conn, world["a"], "email_messages")}
    assert stored["<f1@exempel.example>"]["direction"] == "inbound"
    # A sent message the member filed in a folder of their own is still theirs.
    assert stored["<f2@exempel.example>"]["direction"] == "outbound"


async def test_conversation_replies_from_new_addresses_and_bounces_are_stored(
    db: Database, world: dict[str, Any], app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    await _contact(owner_conn, world["a"], ["bertil.bok@exempel-grossisten.example"])
    sent = msg(
        "o1",
        world["anna_address"],
        ["bertil.bok@exempel-grossisten.example"],
        folder="sentitems",
        conversation="thread-1",
    )
    reply = msg("r1", "kollega@annan-firma.test", [world["anna_address"]], conversation="thread-1")
    bounce = msg(
        "b1", "mailer-daemon@exempel.example", [world["anna_address"]], conversation="thread-1"
    )
    stranger = msg("s1", "kollega@annan-firma.test", [world["anna_address"]], conversation="other")
    await _ingest(db, world["anna_box"], world["anna_links"], [sent])
    await _ingest(db, world["anna_box"], world["anna_links"], [reply, bounce, stranger])
    stored = {m["dedupe_key"]: m for m in await _rows(app_conn, world["a"], "email_messages")}
    assert set(stored) == {"<o1@exempel.example>", "<r1@exempel.example>", "<b1@exempel.example>"}
    assert stored["<o1@exempel.example>"]["direction"] == "outbound"
    participants = await _rows(app_conn, world["a"], "email_participants")
    new_address = next(p for p in participants if p["address"] == "kollega@annan-firma.test")
    assert new_address["matched_by"] == "conversation"
    assert await _counts(app_conn, world["b"]) == ZERO


async def test_two_members_seeing_one_email_give_one_message_and_two_sources(
    db: Database, world: dict[str, Any], app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    await _contact(owner_conn, world["a"], ["bertil.bok@exempel-grossisten.example"])
    shared = msg(
        "x1", "bertil.bok@exempel-grossisten.example", [world["anna_address"], world["bo_address"]]
    )
    await _ingest(db, world["anna_box"], world["anna_links"], [shared])
    await _ingest(
        db, world["bo_box"], world["bo_links"], [replace(shared, provider_message_id="bo-x1")]
    )
    assert len(await _rows(app_conn, world["a"], "email_messages")) == 1
    sources = await _rows(app_conn, world["a"], "email_message_sources")
    assert {s["mail_account_id"] for s in sources} == {
        world["anna_box"].mail_account_id,
        world["bo_box"].mail_account_id,
    }


async def test_isolation_between_the_two_organizations(
    db: Database, world: dict[str, Any], app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    only_b = "cecilia@exempel-bryggeri.example"
    both = "delad@exempel-gemensam.example"
    b_contact = await _contact(owner_conn, world["b"], [only_b])
    await _contact(owner_conn, world["a"], [both])
    await _contact(owner_conn, world["b"], [both])
    bodies = await _ingest(
        db,
        world["anna_box"],
        world["anna_links"],
        [msg("iso1", only_b, [world["anna_address"]]), msg("iso2", both, [world["anna_address"]])],
    )
    a_keys = {m["dedupe_key"] for m in await _rows(app_conn, world["a"], "email_messages")}
    b_rows = await _rows(app_conn, world["b"], "email_messages")
    assert a_keys == {"<iso2@exempel.example>"}
    assert {m["dedupe_key"] for m in b_rows} == {"<iso1@exempel.example>", "<iso2@exempel.example>"}
    a_ids = {m["id"] for m in await _rows(app_conn, world["a"], "email_messages")}
    assert a_ids.isdisjoint({m["id"] for m in b_rows})
    assert sorted(bodies.calls) == ["pm-iso1", "pm-iso2"]  # once each, even for two orgs

    # Bo's mailbox feeds only A: B's contact is not matched even with the same address.
    await _ingest(
        db, world["bo_box"], world["bo_links"], [msg("iso3", only_b, [world["bo_address"]])]
    )
    assert "<iso3@exempel.example>" not in {
        m["dedupe_key"] for m in await _rows(app_conn, world["a"], "email_messages")
    }

    # The composite FK refuses a participant in A linked to B's contact.
    a_message = next(iter(a_ids))
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        async with in_context(app_conn, org_id=world["a"]):
            await app_conn.execute(
                "insert into email_participants (organization_id, email_message_id, role,"
                " address, contact_id) values (%s, %s, 'to', 'x@exempel.test', %s)",
                (world["a"], a_message, b_contact),
            )

    # FORCE RLS: a raw select in A shows none of B's rows.
    for table in TABLES:
        async with in_context(app_conn, org_id=world["a"]):
            cur = await app_conn.execute(f"select organization_id from {table}")  # noqa: S608
            assert {r["organization_id"] for r in await cur.fetchall()} <= {world["a"]}


async def test_reingesting_a_page_is_idempotent(
    db: Database, world: dict[str, Any], app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    await _contact(owner_conn, world["a"], ["bertil.bok@exempel-grossisten.example"])
    page = [
        msg("p1", "bertil.bok@exempel-grossisten.example", [world["anna_address"]]),
        msg(
            "p2", "bertil.bok@exempel-grossisten.example", [world["anna_address"]], internet_id=None
        ),
    ]
    await _ingest(db, world["anna_box"], world["anna_links"], page)
    before = await _counts(app_conn, world["a"])
    await _ingest(db, world["anna_box"], world["anna_links"], page)
    assert (
        await _counts(app_conn, world["a"])
        == before
        == {"email_messages": 2, "email_message_sources": 2, "email_participants": 4}
    )
    keys = {m["dedupe_key"] for m in await _rows(app_conn, world["a"], "email_messages")}
    assert "provider:pm-p2" in keys


async def test_company_domain_matching_follows_the_org_setting(
    db: Database, world: dict[str, Any], app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    await _company(owner_conn, world["a"], "exempel-grossisten.example")
    async with in_context(owner_conn, org_id=world["a"]):
        await owner_conn.execute(
            "update organizations set settings = jsonb_set(settings, '{mail}',"
            " '{\"match_company_domain\": false}') where id = %s",
            (world["a"],),
        )
    await _ingest(
        db,
        world["anna_box"],
        world["anna_links"],
        [msg("dom1", "lager@exempel-grossisten.example", [world["anna_address"]])],
    )
    assert await _counts(app_conn, world["a"]) == ZERO


async def test_flag_and_link_changes_write_history_as_the_mail_sync(
    db: Database, world: dict[str, Any], app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    contact = await _contact(owner_conn, world["a"], ["bertil.bok@exempel-grossisten.example"])
    other = await _contact(owner_conn, world["a"], ["ny@exempel-grossisten.example"])
    await _ingest(
        db,
        world["anna_box"],
        world["anna_links"],
        [msg("h1", "bertil.bok@exempel-grossisten.example", [world["anna_address"]])],
    )
    [message] = await _rows(app_conn, world["a"], "email_messages")
    participant = next(
        p
        for p in await _rows(app_conn, world["a"], "email_participants")
        if p["contact_id"] == contact
    )
    async with app_conn.transaction():
        await app_conn.execute(
            "select set_config('app.org_id', %s, true),"
            " set_config('app.actor_type', 'system', true),"
            " set_config('app.source', 'email-sync', true)",
            (str(world["a"]),),
        )
        await app_conn.execute(
            "update email_messages set is_bounce = true where id = %s", (message["id"],)
        )
        await app_conn.execute(
            "update email_participants set contact_id = %s where id = %s",
            (other, participant["id"]),
        )
    async with in_context(app_conn, org_id=world["a"]):
        cur = await app_conn.execute(
            "select entity_type, field, old_value, new_value, actor_type, source from record_events"
            " where organization_id = %s and action = 'updated'"
            " and entity_type in ('email_message', 'email_participant')",
            (world["a"],),
        )
        events = {(r["entity_type"], r["field"]): r for r in await cur.fetchall()}
        cur = await app_conn.execute(
            "select new_value from record_events where entity_id = %s and action = 'created'",
            (message["id"],),
        )
        created = (await cur.fetchone())["new_value"]
    bounce = events[("email_message", "is_bounce")]
    assert (bounce["old_value"], bounce["new_value"]) == (False, True)
    assert (bounce["actor_type"], bounce["source"]) == ("system", "email-sync")
    link = events[("email_participant", "contact_id")]
    assert (link["old_value"], link["new_value"]) == (str(contact), str(other))
    # Subjects and bodies are kept out of history.
    assert "subject" not in created and "body_text" not in created
