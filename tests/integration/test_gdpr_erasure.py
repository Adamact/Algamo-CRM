"""Permanent erasure of a contact (#116), against a real Postgres: the cascade, the
database functions' guards, suppressions, the journal, replay after a restore, the API's
permissions, and isolation between two organizations that hold the same person."""

import json
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import psycopg
import pytest
from psycopg import errors, sql
from psycopg.types.json import Jsonb

from crm.core.config import Settings, get_settings
from crm.core.db import Database
from crm.gdpr import erasure, journal, replay
from crm.gdpr.email_hash import email_hash, suppression_key
from crm.gdpr.suppression import is_suppressed

from .conftest import AppConnection, HarnessDatabase
from .tenancy import add_member, create_org, create_user, in_context, sign_in

pytestmark = pytest.mark.integration

# Unique, so a scan of every column proves the person is gone.
FIRST, LAST = "Ölmira", "Testsson"
ADDRESSES = ("olmira.testsson@radera.example", "olmira@privat.example")
DUPLICATE_ADDRESS = "olmira.t@radera.example"
TRACES = ("%lmira%", "%testsson%")


@pytest.fixture(autouse=True)
def journal_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    directory = tmp_path / "gdpr-journal"
    monkeypatch.setenv("GDPR_JOURNAL_DIR", str(directory))
    get_settings.cache_clear()
    return directory


@pytest.fixture
def settings(journal_dir: Path) -> Settings:
    return get_settings()


@dataclass
class Side:
    org: uuid.UUID
    slug: str
    admin: uuid.UUID
    member: uuid.UUID
    subject: uuid.UUID
    duplicate: uuid.UUID
    other: uuid.UUID
    ids: dict[str, uuid.UUID] = field(default_factory=dict)


async def _one(conn: AppConnection, query: str, params: tuple[Any, ...]) -> uuid.UUID:
    cur = await conn.execute(query.encode(), params)
    row = await cur.fetchone()
    assert row is not None
    return row["id"]


async def _message(
    owner: AppConnection,
    side: Side,
    account: uuid.UUID,
    subject: str,
    from_address: str,
    participants: list[tuple[str, str, uuid.UUID | None]],
) -> uuid.UUID:
    message = await _one(
        owner,
        "insert into email_messages (organization_id, dedupe_key, direction, subject,"
        " body_text, body_preview, from_address, from_name, conversation_id, sent_at)"
        " values (%s, %s, 'inbound', %s, %s, %s, %s, %s, 'konversation-1', now()) returning id",
        (
            side.org,
            uuid.uuid4().hex,
            subject,
            f"Hej! {subject}",
            subject,
            from_address,
            from_address.split("@")[0],
        ),
    )
    for role, address, contact in participants:
        await owner.execute(
            "insert into email_participants (organization_id, email_message_id, role, address,"
            " display_name, contact_id) values (%s, %s, %s, %s, %s, %s)",
            (side.org, message, role, address, address.split("@")[0], contact),
        )
    await owner.execute(
        "insert into email_message_sources (organization_id, email_message_id,"
        " mail_account_id, user_id, provider_message_id, folder_id)"
        " values (%s, %s, %s, %s, %s, 'inbox')",
        (side.org, message, account, side.member, uuid.uuid4().hex),
    )
    return message


async def _build_side(owner: AppConnection, name: str) -> Side:
    slug = f"radera-{uuid.uuid4().hex[:10]}"
    org = await create_org(owner, name, slug)
    admin, member = await create_user(owner), await create_user(owner)
    await add_member(owner, org, admin, "admin")
    await add_member(owner, org, member, "member")
    async with in_context(owner, user_id=member):
        account = await _one(
            owner,
            "insert into mail_accounts (user_id, provider, email_address, provider_account_id)"
            " values (%s, 'microsoft', %s, %s) returning id",
            (member, f"medlem.{uuid.uuid4().hex[:6]}@example.com", uuid.uuid4().hex),
        )
    async with in_context(owner, org_id=org, user_id=admin):
        person = (
            "insert into people (organization_id, first_name, last_name, outreach_status,"
            " description, custom_fields) values (%s, %s, %s, 'not_contacted', %s, %s)"
            " returning id"
        )
        subject = await _one(
            owner, person, (org, FIRST, LAST, f"{FIRST} gillar segling", Jsonb({"smek": FIRST}))
        )
        duplicate = await _one(owner, person, (org, FIRST, "T.", None, Jsonb({})))
        other = await _one(owner, person, (org, "Kvar", "Kvarsson", None, Jsonb({})))
        side = Side(org, slug, admin, member, subject, duplicate, other)
        await owner.execute(
            "update people set merged_into_id = %s, deleted_at = now() where id = %s",
            (subject, duplicate),
        )
        for index, address in enumerate(ADDRESSES):
            await owner.execute(
                "insert into person_emails (organization_id, person_id, email, is_primary)"
                " values (%s, %s, %s, %s)",
                (org, subject, address, index == 0),
            )
        await owner.execute(
            "insert into person_emails (organization_id, person_id, email, is_primary)"
            " values (%s, %s, %s, true), (%s, %s, 'kvar@radera.example', true)",
            (org, duplicate, DUPLICATE_ADDRESS, org, other),
        )
        tag = await _one(
            owner,
            "insert into tags (organization_id, name) values (%s, 'VIP') returning id",
            (org,),
        )
        await owner.execute(
            "insert into person_tags (organization_id, person_id, tag_id) values (%s, %s, %s)",
            (org, subject, tag),
        )
        note = "insert into notes (organization_id, title, body, body_text) values (%s, %s, %s, %s) returning id"  # noqa: E501
        own_note = await _one(
            owner, note, (org, f"Samtal med {FIRST}", Jsonb({"t": LAST}), f"{FIRST} {LAST} ringde")
        )
        shared_note = await _one(owner, note, (org, "Möte med flera", Jsonb({}), "Agenda"))
        other_note = await _one(owner, note, (org, "Bara Kvar", Jsonb({}), "Text"))
        for note_id, person_id in (
            (own_note, subject),
            (shared_note, subject),
            (shared_note, other),
            (other_note, other),
        ):
            await owner.execute(
                "insert into note_links (organization_id, note_id, person_id) values (%s, %s, %s)",
                (org, note_id, person_id),
            )
        own_task = await _one(
            owner,
            "insert into tasks (organization_id, title) values (%s, %s) returning id",
            (org, f"Ring {FIRST} {LAST}"),
        )
        await owner.execute(
            "insert into task_links (organization_id, task_id, person_id) values (%s, %s, %s)",
            (org, own_task, subject),
        )
        pipeline = await _one(
            owner,
            "insert into pipelines (organization_id, name, kind, currency, position)"
            " values (%s, 'Radering', 'sales', 'SEK', 98) returning id",
            (org,),
        )
        stage = await _one(
            owner,
            "insert into pipeline_stages (organization_id, pipeline_id, key, name, category,"
            " position) values (%s, %s, 'r', 'R', 'open', 0) returning id",
            (org, pipeline),
        )
        deal = await _one(
            owner,
            "insert into deals (organization_id, name, pipeline_id, stage_id, currency,"
            " position, primary_contact_id) values (%s, 'Sponsring 2027', %s, %s, 'SEK', 'a', %s)"
            " returning id",
            (org, pipeline, stage, subject),
        )
        # A sent quote with the subject as contact person: its foreign key once made the
        # whole erasure fail.
        company = await _one(
            owner,
            "insert into companies (organization_id, name, status)"
            " values (%s, 'Offertmottagare AB', 'lead') returning id",
            (org,),
        )
        quote = await _one(
            owner,
            "insert into quotes (organization_id, deal_id, company_id, contact_person_id,"
            " quote_number, title, status) values (%s, %s, %s, %s, 'OFF-2026-0001',"
            " 'Sponsring 2027', 'sent') returning id",
            (org, deal, company, subject),
        )
        # The public API keeps a created record's response for Idempotency-Key replays.
        api_key = await _one(
            owner,
            "insert into api_keys (organization_id, name, key_prefix, key_hash, scopes)"
            " values (%s, 'Webbformulär', %s, %s, array['read', 'write']) returning id",
            (org, uuid.uuid4().hex[:8], uuid.uuid4().bytes * 2),
        )
        await owner.execute(
            "insert into api_idempotency_keys (organization_id, api_key_id, idempotency_key,"
            " request_hash, response_status, response_body) values (%s, %s, 'skapa-1', %s,"
            " 201, %s)",
            (
                org,
                api_key,
                uuid.uuid4().bytes * 2,
                Jsonb({"data": {"id": str(subject), "first_name": FIRST, "last_name": LAST}}),
            ),
        )
        await owner.execute(
            "insert into favorites (organization_id, user_id, target_type, target_id, position)"
            " values (%s, %s, 'person', %s, 'a')",
            (org, member, subject),
        )
        from_subject = await _message(
            owner, side, account, "Offert", ADDRESSES[0],
            [("from", ADDRESSES[0], subject), ("to", "medlem@example.com", None)],
        )  # fmt: skip
        by_address = await _message(
            owner, side, account, "Kopia", "kvar@radera.example",
            [("from", "kvar@radera.example", other), ("cc", ADDRESSES[1], None)],
        )  # fmt: skip
        unrelated = await _message(
            owner, side, account, "Svar", "kvar@radera.example",
            [("from", "kvar@radera.example", other), ("to", "medlem@example.com", None)],
        )  # fmt: skip
        batch = await _one(
            owner,
            "insert into import_batches (organization_id, created_by_user_id, name)"
            " values (%s, %s, 'Import') returning id",
            (org, admin),
        )
        source = await _one(
            owner,
            "insert into import_sources (organization_id, batch_id, position, file_name,"
            " file_size_bytes, file_sha256, shape) values (%s, %s, 0, 'kontakter.csv', 10, %s,"
            " 'contacts') returning id",
            (org, batch, "0" * 64),
        )
        await owner.execute(
            "insert into import_rows (organization_id, batch_id, source_id, source_row_number,"
            " entity_type, group_key, values, status, result_record_id)"
            " values (%s, %s, %s, 1, 'contact', 'g', %s, 'committed', %s)",
            (org, batch, source, Jsonb({"first_name": FIRST, "last_name": LAST}), subject),
        )
        await owner.execute(
            "insert into merge_operations (organization_id, entity_type, survivor_id, merged_id,"
            " survivor_snapshot, merged_snapshot) values (%s, 'person', %s, %s, %s, %s)",
            (org, subject, duplicate, Jsonb({"first_name": FIRST}), Jsonb({"last_name": "T."})),
        )
        # Prepared emails (#74): one to the subject, one to a colleague with the subject
        # on Cc, and one that has nothing to do with the subject.
        draft = (
            "insert into email_drafts (id, organization_id, user_id, contact_id, to_addresses,"
            " cc_addresses, subject, body_text, open_method, status)"
            " values (gen_random_uuid(), %s, %s, %s, %s, %s, %s, %s, 'eml', 'created')"
            " returning id"
        )
        own_draft = await _one(
            owner,
            draft,
            (org, member, subject, [ADDRESSES[0]], [], f"Hej {FIRST}", f"Hej {FIRST} {LAST}!"),
        )
        cc_draft = await _one(
            owner,
            draft,
            (org, member, other, ["kvar@radera.example"], [ADDRESSES[1]], "Kopia", "Hej Kvar!"),
        )
        other_draft = await _one(
            owner, draft, (org, member, other, ["kvar@radera.example"], [], "Hej", "Hej Kvar!")
        )
        # The kept draft was sent as a message the subject is on Cc of: the message
        # goes, the draft stays without the link.
        await owner.execute(
            "update email_drafts set sent_message_id = %s where id = %s", (by_address, other_draft)
        )
        # Follow-ups (#87): the subject's outreach and what it started go; another
        # contact's stay. The subject's draft and message are linked from them.
        event = (
            "insert into outreach_events (organization_id, contact_id, type, occurred_at,"
            " source, email_draft_id, email_message_id, subject)"
            " values (%s, %s, 'sent', now(), 'manual', %s, %s, %s) returning id"
        )
        own_event = await _one(owner, event, (org, subject, own_draft, from_subject, FIRST))
        other_event = await _one(owner, event, (org, other, other_draft, None, "Hej"))
        follow_up = (
            "insert into follow_ups (organization_id, contact_id, owner_user_id, kind,"
            " attempt_number, due_date, original_due_date, trigger_event_id, note)"
            " values (%s, %s, %s, 'no_reply', 1, current_date, current_date, %s, %s) returning id"
        )
        own_follow_up = await _one(
            owner, follow_up, (org, subject, member, own_event, f"Ring {FIRST}")
        )
        other_follow_up = await _one(owner, follow_up, (org, other, member, other_event, None))
        await owner.execute(
            "update email_drafts set follow_up_id = %s where id = %s", (own_follow_up, cc_draft)
        )
        # Newsletter consent (#138): the proof (wording, IP address, user agent) goes.
        await owner.execute(
            "insert into marketing_consents (organization_id, person_id, email_hash, email,"
            " basis, status, source, consent_text, ip_address, user_agent, requested_at,"
            " confirmed_at) values (%s, %s, %s, %s, 'double_opt_in', 'confirmed',"
            " 'website_form', %s, '192.0.2.10', 'Testläsare/1.0', now(), now())",
            (
                org,
                subject,
                email_hash(get_settings(), org, ADDRESSES[0]),
                ADDRESSES[0],
                f"Ja, {FIRST} vill ha nyhetsbrevet",
            ),
        )
    side.ids = {
        "own_event": own_event,
        "other_event": other_event,
        "own_follow_up": own_follow_up,
        "other_follow_up": other_follow_up,
        "own_draft": own_draft,
        "cc_draft": cc_draft,
        "other_draft": other_draft,
        "own_note": own_note,
        "shared_note": shared_note,
        "other_note": other_note,
        "own_task": own_task,
        "deal": deal,
        "quote": quote,
        "from_subject": from_subject,
        "by_address": by_address,
        "unrelated": unrelated,
    }
    return side


@pytest.fixture
async def world(owner_conn: AppConnection) -> dict[str, Side]:
    """The same person, with the same addresses, in two organizations."""
    return {
        "a": await _build_side(owner_conn, "Radering A"),
        "b": await _build_side(owner_conn, "Radering B"),
    }


async def traces(owner: AppConnection, org: uuid.UUID) -> dict[str, int]:
    """Rows per table of the organization in which any column holds the subject's name or
    address (every column, as JSON text)."""
    cur = await owner.execute(
        "select table_name from information_schema.columns where table_schema = 'public'"
        " and column_name = 'organization_id' order by table_name"
    )
    tables = [row["table_name"] for row in await cur.fetchall()]
    found: dict[str, int] = {}
    async with in_context(owner, org_id=org):
        for table in tables:
            cur = await owner.execute(
                sql.SQL(
                    "select count(*) as n from {} t where t.organization_id = %s"
                    " and to_jsonb(t)::text ilike any(%s)"
                ).format(sql.Identifier(table)),
                (org, list(TRACES)),
            )
            row = await cur.fetchone()
            if row and row["n"]:
                found[table] = row["n"]
    return found


async def _exists(owner: AppConnection, org: uuid.UUID, table: str, row_id: uuid.UUID) -> bool:
    async with in_context(owner, org_id=org):
        cur = await owner.execute(
            sql.SQL("select 1 from {} where id = %s").format(sql.Identifier(table)), (row_id,)
        )
        return await cur.fetchone() is not None


async def _erase(
    app_conn: AppConnection, settings: Settings, side: Side, **options: Any
) -> erasure.Result:
    async with in_context(app_conn, org_id=side.org, user_id=side.admin):
        return await erasure.erase(
            app_conn,
            settings,
            side.org,
            options.pop("contact", side.subject),
            reason="subject_request",
            note=options.pop("note", "Begäran per telefon"),
            actor_user_id=side.admin,
            **options,
        )


async def test_erasure_removes_every_trace_in_this_organization_only(
    owner_conn: AppConnection,
    app_conn: AppConnection,
    world: dict[str, Side],
    settings: Settings,
    journal_dir: Path,
) -> None:
    a, b = world["a"], world["b"]
    before_b = await traces(owner_conn, b.org)
    assert {"people", "person_emails", "notes", "email_messages"} <= set(
        await traces(owner_conn, a.org)
    )

    async with in_context(app_conn, org_id=a.org, user_id=a.admin):
        shown = await erasure.preview(app_conn, a.org, a.subject)
    result = await _erase(app_conn, settings, a, journal_dir=journal_dir)

    assert await traces(owner_conn, a.org) == {}
    assert result.counts == shown["counts"]
    assert result.counts == {
        "contacts": 2,  # the subject and the duplicate merged into it
        "email_addresses": 3,
        "notes": 1,
        "notes_to_review": 1,
        "tasks": 1,
        "tasks_kept": 0,
        "files": 0,
        "email_messages": 2,
        "email_messages_shared": 2,
        "email_drafts": 2,
        "follow_ups": 2,
        "deals_unlinked": 1,
        "quotes_unlinked": 1,
        "tags": 1,
        "favorites": 1,
        "newsletter_consents": 1,
        "history_events": result.counts["history_events"],
    }
    assert result.counts["history_events"] > 0
    assert result.notes_to_review == [{"id": str(a.ids["shared_note"]), "title": "Möte med flera"}]

    # Gone: the person, the duplicate, their own note and task, the messages they took
    # part in. Kept: the colleague, shared and unrelated notes, the unrelated message of
    # the same conversation, and the deal (without its contact).
    for table, key, expected in (
        ("notes", "own_note", False),
        ("notes", "shared_note", True),
        ("notes", "other_note", True),
        ("tasks", "own_task", False),
        ("email_messages", "from_subject", False),
        ("email_messages", "by_address", False),
        ("email_messages", "unrelated", True),
        ("email_drafts", "own_draft", False),
        ("email_drafts", "cc_draft", False),
        ("email_drafts", "other_draft", True),
        ("outreach_events", "own_event", False),
        ("outreach_events", "other_event", True),
        ("follow_ups", "own_follow_up", False),
        ("follow_ups", "other_follow_up", True),
        ("deals", "deal", True),
        ("quotes", "quote", True),
    ):
        assert await _exists(owner_conn, a.org, table, a.ids[key]) is expected, key
    assert not await _exists(owner_conn, a.org, "people", a.subject)
    assert not await _exists(owner_conn, a.org, "people", a.duplicate)
    assert await _exists(owner_conn, a.org, "people", a.other)
    async with in_context(owner_conn, org_id=a.org):
        cur = await owner_conn.execute(
            "select primary_contact_id from deals where id = %s", (a.ids["deal"],)
        )
        assert await cur.fetchone() == {"primary_contact_id": None}
        cur = await owner_conn.execute(
            "select contact_person_id from quotes where id = %s", (a.ids["quote"],)
        )
        assert await cur.fetchone() == {"contact_person_id": None}
        cur = await owner_conn.execute(
            "select sent_message_id from email_drafts where id = %s", (a.ids["other_draft"],)
        )
        assert await cur.fetchone() == {"sent_message_id": None}
        cur = await owner_conn.execute(
            "select count(*) as n from email_participants where email_message_id = any(%s)",
            ([a.ids["from_subject"], a.ids["by_address"]],),
        )
        assert await cur.fetchone() == {"n": 0}

    # Organization B holds the same person and is untouched.
    assert await traces(owner_conn, b.org) == before_b
    assert await _exists(owner_conn, b.org, "people", b.subject)
    async with in_context(owner_conn, org_id=b.org):
        for table in ("gdpr_suppressions", "gdpr_erasure_log"):
            cur = await owner_conn.execute(
                sql.SQL("select count(*) as n from {}").format(sql.Identifier(table))
            )
            assert await cur.fetchone() == {"n": 0}, table


async def test_logs_suppressions_and_journal_hold_ids_and_hashes_only(
    owner_conn: AppConnection,
    app_conn: AppConnection,
    world: dict[str, Side],
    settings: Settings,
    journal_dir: Path,
) -> None:
    a, b = world["a"], world["b"]
    result = await _erase(app_conn, settings, a, journal_dir=journal_dir)
    hashes = [email_hash(settings, a.org, x) for x in (*ADDRESSES, DUPLICATE_ADDRESS)]

    async with in_context(owner_conn, org_id=a.org):
        cur = await owner_conn.execute(
            "select id, subject_contact_id, email_hashes, erased_by, reason, note, replayed,"
            " counts from gdpr_erasure_log where organization_id = %s",
            (a.org,),
        )
        log = await cur.fetchall()
        cur = await owner_conn.execute(
            "select email_hash, reason, created_by from gdpr_suppressions"
            " where organization_id = %s order by email_hash",
            (a.org,),
        )
        suppressions = await cur.fetchall()
        cur = await owner_conn.execute(
            "select actor_user_id, target_type, target_id, metadata from audit_log"
            " where organization_id = %s and action = 'gdpr.erasure'",
            (a.org,),
        )
        audit = await cur.fetchall()
    assert len(log) == 1
    assert log[0] | {"email_hashes": sorted(log[0]["email_hashes"])} == {
        "id": result.erasure_id,
        "subject_contact_id": a.subject,
        "email_hashes": sorted(hashes),
        "erased_by": a.admin,
        "reason": "subject_request",
        "note": "Begäran per telefon",
        "replayed": False,
        "counts": result.counts,
    }
    # One suppression per address, hashed per organization.
    assert [s["email_hash"] for s in suppressions] == sorted(hashes)
    assert {(s["reason"], s["created_by"]) for s in suppressions} == {("subject_request", a.admin)}
    assert email_hash(settings, b.org, ADDRESSES[0]) not in hashes
    assert audit == [
        {
            "actor_user_id": a.admin,
            "target_type": "person",
            "target_id": a.subject,
            "metadata": {
                "erasure_id": str(result.erasure_id),
                "reason": "subject_request",
                "counts": result.counts,
            },
        }
    ]

    async with in_context(app_conn, org_id=a.org):
        assert await is_suppressed(app_conn, settings, a.org, " Olmira.Testsson@RADERA.example ")
        assert not await is_suppressed(app_conn, settings, a.org, "kvar@radera.example")
        assert not await is_suppressed(app_conn, settings, a.org, "inte en adress")
    async with in_context(app_conn, org_id=b.org):
        assert not await is_suppressed(app_conn, settings, b.org, ADDRESSES[0])

    lines = (journal_dir / f"{datetime.now(UTC):%Y-%m}.jsonl").read_text("utf-8").splitlines()
    assert len(lines) == 1
    entry = json.loads(lines[0])
    assert entry | {"email_hashes": sorted(entry["email_hashes"])} == {
        "erasure_id": str(result.erasure_id),
        "org_id": str(a.org),
        "contact_id": str(a.subject),
        "email_hashes": sorted(hashes),
        "erased_at": entry["erased_at"],
    }
    assert "lmira" not in lines[0].lower() and "@" not in lines[0]


async def test_a_contact_without_an_address_can_be_erased(
    owner_conn: AppConnection, app_conn: AppConnection, world: dict[str, Side], settings: Settings
) -> None:
    a = world["a"]
    async with in_context(owner_conn, org_id=a.org, user_id=a.admin):
        lonely = await _one(
            owner_conn,
            "insert into people (organization_id, first_name, outreach_status, deleted_at)"
            " values (%s, 'Utan Adress', 'not_contacted', now()) returning id",
            (a.org,),
        )

    result = await _erase(app_conn, settings, a, contact=lonely)  # soft-deleted, no address

    assert result.email_hashes == []
    assert result.counts["contacts"] == 1 and result.counts["email_addresses"] == 0
    assert not await _exists(owner_conn, a.org, "people", lonely)
    assert await _exists(owner_conn, a.org, "people", a.subject)


async def test_nothing_is_deleted_when_the_journal_cannot_be_written(
    owner_conn: AppConnection,
    app_conn: AppConnection,
    world: dict[str, Side],
    settings: Settings,
    tmp_path: Path,
) -> None:
    a = world["a"]
    blocker = tmp_path / "en-fil"
    blocker.write_text("inte en katalog", encoding="utf-8")
    before = await traces(owner_conn, a.org)

    with pytest.raises(journal.JournalError):
        await _erase(app_conn, settings, a, journal_dir=blocker / "journal")

    assert await traces(owner_conn, a.org) == before
    assert await _exists(owner_conn, a.org, "people", a.subject)
    async with in_context(owner_conn, org_id=a.org):
        cur = await owner_conn.execute(
            "select (select count(*) from gdpr_erasure_log) + (select count(*) from"
            " gdpr_suppressions) as n"
        )
        assert await cur.fetchone() == {"n": 0}


async def test_the_database_functions_refuse_everything_outside_a_logged_erasure(
    app_conn: AppConnection, world: dict[str, Side]
) -> None:
    a, b = world["a"], world["b"]

    async def refused(statement: str, params: tuple[Any, ...], org: uuid.UUID = a.org) -> None:
        with pytest.raises(errors.InsufficientPrivilege):
            async with in_context(app_conn, org_id=org, user_id=a.admin):
                await app_conn.execute(statement.encode(), params)

    delete_rows = "select crm_gdpr_delete_rows('public.people'::regclass, %s)"
    # Without a begun erasure.
    await refused(delete_rows, ([a.other],))
    # A direct hard delete, and a direct change of history, as the app role.
    await refused("delete from people where id = %s", (a.other,))
    await refused("delete from record_events where entity_id = %s", (a.other,))
    await refused("update record_events set new_value = null where entity_id = %s", (a.other,))
    await refused("update gdpr_erasure_log set reason = 'other'", ())
    await refused("delete from gdpr_suppressions", ())
    await refused("insert into gdpr_erasable_tables values ('companies')", ())
    # Another organization's contact cannot even be begun.
    await refused("select crm_gdpr_begin_erasure(%s, '{}', 'other', %s)", (b.subject, a.admin))

    async def within_erasure(statement: str, params: tuple[Any, ...]) -> None:
        with pytest.raises(errors.InsufficientPrivilege):
            async with in_context(app_conn, org_id=a.org, user_id=a.admin):
                await app_conn.execute(
                    "select crm_gdpr_begin_erasure(%s, '{}', 'other', %s)", (a.subject, a.admin)
                )
                await app_conn.execute(statement.encode(), params)

    # With one begun: a table that is not on the allowlist, and another organization's rows.
    await within_erasure("select crm_gdpr_delete_rows('public.companies'::regclass, %s)", ([],))
    await within_erasure(
        "select crm_gdpr_delete_rows('public.record_events'::regclass, %s)", ([a.other],)
    )
    await within_erasure(delete_rows, ([b.other],))

    # Every refusal rolled back: no log row was left behind.
    async with in_context(app_conn, org_id=a.org):
        cur = await app_conn.execute("select count(*) as n from gdpr_erasure_log")
        assert await cur.fetchone() == {"n": 0}


async def test_the_allowlist_table_mirrors_the_code(app_conn: AppConnection) -> None:
    cur = await app_conn.execute("select table_name from gdpr_erasable_tables")
    assert {row["table_name"] for row in await cur.fetchall()} == set(erasure.ERASABLE_TABLES)


@pytest.fixture
async def db(test_database: HarnessDatabase) -> AsyncIterator[Database]:
    database = Database(test_database.app_url, max_size=2)
    await database.open()
    try:
        yield database
    finally:
        await database.close()


async def test_replay_erases_again_what_a_restore_brought_back(
    owner_conn: AppConnection,
    app_conn: AppConnection,
    world: dict[str, Side],
    settings: Settings,
    journal_dir: Path,
    db: Database,
) -> None:
    a, b = world["a"], world["b"]
    started = datetime.now(UTC) - timedelta(minutes=1)

    # An erasure whose journal line exists while the database does not know about it:
    # exactly the state after restoring a backup taken before the erasure.
    class Restore(Exception):
        pass

    with pytest.raises(Restore):
        async with in_context(app_conn, org_id=a.org, user_id=a.admin):
            await erasure.erase(
                app_conn, settings, a.org, a.subject, reason="objection", note=None,
                actor_user_id=a.admin, journal_dir=journal_dir,
            )  # fmt: skip
            raise Restore
    assert await _exists(owner_conn, a.org, "people", a.subject)
    # After the restore, the same person was also added once more under one address.
    async with in_context(owner_conn, org_id=a.org, user_id=a.admin):
        again = await _one(
            owner_conn,
            "insert into people (organization_id, first_name, last_name, outreach_status)"
            " values (%s, %s, %s, 'not_contacted') returning id",
            (a.org, FIRST, LAST),
        )
        await owner_conn.execute(
            "update person_emails set person_id = %s where organization_id = %s and email = %s",
            (again, a.org, ADDRESSES[1]),
        )

    report = await replay.replay(db, settings, started, journal_dir)

    assert (report.entries, report.contacts_erased, report.suppressions_added) == (1, 2, 3)
    assert await traces(owner_conn, a.org) == {}
    assert not await _exists(owner_conn, a.org, "people", a.subject)
    assert not await _exists(owner_conn, a.org, "people", again)
    assert await _exists(owner_conn, b.org, "people", b.subject)
    async with in_context(owner_conn, org_id=a.org):
        cur = await owner_conn.execute(
            "select replayed, erased_by from gdpr_erasure_log where organization_id = %s", (a.org,)
        )
        assert await cur.fetchall() == [{"replayed": True, "erased_by": None}] * 2
        cur = await owner_conn.execute(
            "select actor_type, metadata -> 'counts' ->> 'contacts' as contacts from audit_log"
            " where organization_id = %s and action = 'gdpr.erasure_replayed'",
            (a.org,),
        )
        assert len(await cur.fetchall()) == 2
    async with in_context(app_conn, org_id=a.org):
        for address in (*ADDRESSES, DUPLICATE_ADDRESS):
            assert await is_suppressed(app_conn, settings, a.org, address)

    # Idempotent: a second run finds nothing to do, and nothing is appended to the journal.
    second = await replay.replay(db, settings, started, journal_dir)
    assert (second.entries, second.contacts_erased, second.suppressions_added) == (1, 0, 0)
    assert len(list(journal.read(journal_dir))) == 1
    # Entries before `since` are left alone.
    later = await replay.replay(db, settings, datetime.now(UTC) + timedelta(minutes=1), journal_dir)
    assert later.entries == 0


async def test_only_admins_may_erase_and_ta_bort_stays_a_soft_delete(
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    owner_conn: AppConnection,
    world: dict[str, Side],
    journal_dir: Path,
) -> None:
    a, b = world["a"], world["b"]
    body = {"contact_id": str(a.subject), "reason": "subject_request", "confirmation": "RADERA"}
    preview_url = f"/api/o/{a.slug}/gdpr/erasure-preview"
    wanted = {"contact_id": str(a.subject)}

    await sign_in(app_conn, client, a.member)
    assert (await client.post(preview_url, json=wanted)).status_code == 403
    assert (await client.post(f"/api/o/{a.slug}/gdpr/erasures", json=body)).status_code == 403
    # A member's "Ta bort" is still a soft delete that can be restored.
    removed = await client.delete(f"/api/o/{a.slug}/people/{a.other}")
    assert removed.status_code in (200, 204), removed.text
    async with in_context(owner_conn, org_id=a.org):
        cur = await owner_conn.execute(
            "select deleted_at is not null as soft from people where id = %s", (a.other,)
        )
        assert await cur.fetchone() == {"soft": True}

    await sign_in(app_conn, client, a.admin)
    preview = await client.post(preview_url, json=wanted)
    assert preview.status_code == 200, preview.text
    assert preview.json()["counts"]["email_messages"] == 2
    # Without the typed confirmation, with a wrong reason, or for another organization's
    # contact: nothing happens.
    unconfirmed = await client.post(
        f"/api/o/{a.slug}/gdpr/erasures", json={**body, "confirmation": "radera?"}
    )
    assert (unconfirmed.status_code, unconfirmed.json()["error"]["code"]) == (
        422,
        "confirmation_required",
    )
    wrong = await client.post(f"/api/o/{a.slug}/gdpr/erasures", json={**body, "reason": "x"})
    assert wrong.status_code == 422
    foreign = await client.post(
        f"/api/o/{a.slug}/gdpr/erasures", json={**body, "contact_id": str(b.subject)}
    )
    assert foreign.status_code == 404
    assert await _exists(owner_conn, a.org, "people", a.subject)
    assert await _exists(owner_conn, b.org, "people", b.subject)

    done = await client.post(f"/api/o/{a.slug}/gdpr/erasures", json=body)
    assert done.status_code == 200, done.text
    assert done.json()["counts"]["contacts"] == 2
    assert done.json()["notes_to_review"] == [
        {"id": str(a.ids["shared_note"]), "title": "Möte med flera"}
    ]
    assert not await _exists(owner_conn, a.org, "people", a.subject)
    assert len(list(journal.read(journal_dir))) == 1
    # Erased means gone: the same request again, and the record page, answer 404.
    assert (await client.post(f"/api/o/{a.slug}/gdpr/erasures", json=body)).status_code == 404
    assert (await client.get(f"/api/o/{a.slug}/people/{a.subject}")).status_code == 404


async def test_the_api_aborts_cleanly_when_the_journal_is_unavailable(
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    owner_conn: AppConnection,
    world: dict[str, Side],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    a = world["a"]
    blocker = tmp_path / "spärr"
    blocker.write_text("x", encoding="utf-8")
    monkeypatch.setattr(
        client._transport.app.state.settings,  # type: ignore[attr-defined]
        "__dict__",
        {**client._transport.app.state.settings.__dict__, "gdpr_journal_dir": blocker / "j"},  # type: ignore[attr-defined]
    )
    await sign_in(app_conn, client, a.admin)

    response = await client.post(
        f"/api/o/{a.slug}/gdpr/erasures",
        json={"contact_id": str(a.subject), "reason": "other", "confirmation": "RADERA"},
    )

    assert (response.status_code, response.json()["error"]["code"]) == (
        503,
        "erasure_journal_unavailable",
    )
    assert await _exists(owner_conn, a.org, "people", a.subject)


async def test_without_the_key_on_a_server_erasure_is_refused_and_nothing_is_touched(
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    owner_conn: AppConnection,
    world: dict[str, Side],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    a = world["a"]
    # A staging or production server whose GDPR_SUPPRESSION_KEY is not set yet.
    server = get_settings().model_copy(
        update={"app_env": "production", "gdpr_suppression_key": None}
    )
    monkeypatch.setattr(erasure, "suppression_key", lambda _settings: suppression_key(server))
    before = await traces(owner_conn, a.org)
    await sign_in(app_conn, client, a.admin)

    response = await client.post(
        f"/api/o/{a.slug}/gdpr/erasures",
        json={"contact_id": str(a.subject), "reason": "other", "confirmation": "RADERA"},
    )

    assert (response.status_code, response.json()["error"]["code"]) == (
        503,
        "erasure_not_configured",
    )
    assert await traces(owner_conn, a.org) == before
    async with in_context(owner_conn, org_id=a.org):
        cur = await owner_conn.execute("select count(*) as n from gdpr_erasure_log")
        assert await cur.fetchone() == {"n": 0}
    # The check that #112 will use answers "not suppressed" instead of failing.
    async with in_context(app_conn, org_id=a.org):
        assert not await is_suppressed(app_conn, server, a.org, ADDRESSES[0])


def test_psycopg_is_the_driver() -> None:
    # Keeps the import used when the guards above are skipped on a platform.
    assert psycopg.__version__
