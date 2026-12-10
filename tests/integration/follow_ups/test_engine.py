"""The follow-up engine (#87) against a real Postgres, as the non-superuser app role."""

import asyncio
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any

import psycopg
import pytest

from crm.core import clock
from crm.core.db import Database
from crm.follow_ups import engine
from crm.follow_ups.events import (
    ReplyReceived,
    on_follow_up_changed,
    on_reply_received,
    remove_hook,
)
from crm.follow_ups.models import InvalidState, NotInOrganization, NotVoidable
from crm.tenant import handover
from crm.tenant.tx import org_tx, system_tx
from integration.conftest import AppConnection, HarnessDatabase
from integration.tenancy import add_member, create_org, create_user, in_context
from integration.test_tenant_tx import make_ctx

pytestmark = pytest.mark.integration

# Monday 30 November 2026, 09:00 in Stockholm.
MONDAY = datetime(2026, 11, 30, 8, 0, tzinfo=UTC)


@dataclass
class World:
    org: uuid.UUID
    admin: uuid.UUID
    member: uuid.UUID
    other_member: uuid.UUID
    company: uuid.UUID
    anna: uuid.UUID  # at the company, owned by other_member
    bo: uuid.UUID  # a colleague at the same company
    cilla: uuid.UUID  # no company
    deal: uuid.UUID  # owned by admin


async def _id(conn: AppConnection, query: str, params: tuple[Any, ...]) -> uuid.UUID:
    cur = await conn.execute(query.encode(), params)
    row = await cur.fetchone()
    assert row is not None
    found: uuid.UUID = row["id"]
    return found


async def build_world(owner: AppConnection, name: str = "Uppföljning AB") -> World:
    org = await create_org(owner, name)
    admin, member, other_member = [await create_user(owner) for _ in range(3)]
    await add_member(owner, org, admin, "admin")
    await add_member(owner, org, member, "member")
    await add_member(owner, org, other_member, "member")
    async with in_context(owner, org_id=org, user_id=admin):
        company = await _id(
            owner,
            "insert into companies (organization_id, name, status)"
            " values (%s, 'Exempel Grossisten AB', 'lead')"
            " returning id",
            (org,),
        )
        person = (
            "insert into people (organization_id, first_name, last_name, company_id,"
            " owner_user_id, outreach_status) values (%s, %s, %s, %s, %s, 'not_contacted')"
            " returning id"
        )
        anna = await _id(owner, person, (org, "Anna", "Åkesson", company, other_member))
        bo = await _id(owner, person, (org, "Bo", "Östman", company, None))
        cilla = await _id(owner, person, (org, "Cilla", "Ärlig", None, None))
        pipeline = await _id(
            owner,
            "insert into pipelines (organization_id, name, kind, currency, position)"
            " values (%s, 'Försäljning', 'sales', 'SEK', 99) returning id",
            (org,),
        )
        stage = await _id(
            owner,
            "insert into pipeline_stages (organization_id, pipeline_id, key, name, category,"
            " position) values (%s, %s, 'ny', 'Ny', 'open', 0) returning id",
            (org, pipeline),
        )
        deal = await _id(
            owner,
            "insert into deals (organization_id, name, pipeline_id, stage_id, currency, position,"
            " owner_user_id) values (%s, 'Attestro till Grossisten', %s, %s, 'SEK', 'a0', %s)"
            " returning id",
            (org, pipeline, stage, admin),
        )
    return World(org, admin, member, other_member, company, anna, bo, cilla, deal)


@pytest.fixture
async def world(owner_conn: AppConnection) -> World:
    return await build_world(owner_conn)


@pytest.fixture
async def db(test_database: HarnessDatabase) -> AsyncIterator[Database]:
    database = Database(test_database.app_url)
    await database.open()
    try:
        yield database
    finally:
        await database.close()


async def set_rules(owner: AppConnection, org: uuid.UUID, **rules: Any) -> None:
    async with in_context(owner, org_id=org):
        await owner.execute(
            "insert into org_follow_up_settings (id, organization_id) values (%s, %s)"
            " on conflict (organization_id) do nothing",
            (org, org),
        )
        for column, value in rules.items():
            await owner.execute(
                psycopg.sql.SQL(
                    "update org_follow_up_settings set {} = %s where organization_id = %s"
                ).format(psycopg.sql.Identifier(column)),
                (value, org),
            )


async def follow_ups(
    owner: AppConnection, org: uuid.UUID, contact: uuid.UUID | None = None
) -> list[dict[str, Any]]:
    async with in_context(owner, org_id=org):
        cur = await owner.execute(
            "select * from follow_ups where organization_id = %s"
            " and (%s::uuid is null or contact_id = %s) order by created_at, attempt_number",
            (org, contact, contact),
        )
        return list(await cur.fetchall())


def shape(rows: list[dict[str, Any]]) -> list[tuple[Any, ...]]:
    return [
        (r["kind"], r["attempt_number"], r["status"], r["resolution"], r["due_date"]) for r in rows
    ]


async def sent(
    db: Database, w: World, contact: uuid.UUID, at: datetime, **kwargs: Any
) -> uuid.UUID:
    actor = kwargs.pop("actor_user_id", w.member)
    with clock.freeze(at):
        async with system_tx(db, w.org) as conn:
            return await engine.record_outreach_sent(
                conn, w.org, contact_id=contact, occurred_at=at, actor_user_id=actor, **kwargs
            )


_MEMBER = object()  # replied()'s default actor: the world's member


async def replied(
    db: Database, w: World, contact: uuid.UUID, at: datetime, actor: Any = _MEMBER
) -> uuid.UUID:
    """Record a reply, by the member unless `actor` is given (None: found by mail sync)."""
    with clock.freeze(at):
        async with system_tx(db, w.org) as conn:
            return await engine.record_reply(
                conn,
                w.org,
                contact_id=contact,
                occurred_at=at,
                actor_user_id=w.member if actor is _MEMBER else actor,
            )


async def mail_event(
    owner: AppConnection, w: World, contact: uuid.UUID, event_type: str, at: datetime, **cols: Any
) -> uuid.UUID:
    """An event as MAIL's sync would write it (source graph), not yet applied."""
    values = {
        "organization_id": w.org,
        "contact_id": contact,
        "type": event_type,
        "occurred_at": at,
        "source": "graph",
        "user_id": w.member,
        **cols,
    }
    columns = psycopg.sql.SQL(", ").join(psycopg.sql.Identifier(c) for c in values)
    marks = psycopg.sql.SQL(", ").join(psycopg.sql.Placeholder() for _ in values)
    async with in_context(owner, org_id=w.org):
        cur = await owner.execute(
            psycopg.sql.SQL("insert into outreach_events ({}) values ({}) returning id").format(
                columns, marks
            ),
            list(values.values()),
        )
        row = await cur.fetchone()
    assert row is not None
    created: uuid.UUID = row["id"]
    return created


async def apply(db: Database, w: World, event_id: uuid.UUID) -> None:
    async with system_tx(db, w.org) as conn:
        await engine.apply_outreach_event(conn, w.org, event_id)


# --- sequences ----------------------------------------------------------------------------


async def test_each_send_schedules_the_next_attempt_and_then_a_final_review(
    owner_conn: AppConnection, db: Database, world: World
) -> None:
    await sent(db, world, world.cilla, MONDAY)
    assert shape(await follow_ups(owner_conn, world.org, world.cilla)) == [
        ("no_reply", 1, "open", None, date(2026, 12, 4))
    ]

    await sent(db, world, world.cilla, datetime(2026, 12, 4, 9, tzinfo=UTC))
    await sent(db, world, world.cilla, datetime(2026, 12, 10, 9, tzinfo=UTC))
    await sent(db, world, world.cilla, datetime(2026, 12, 16, 9, tzinfo=UTC))

    rows = await follow_ups(owner_conn, world.org, world.cilla)
    assert shape(rows) == [
        ("no_reply", 1, "done", "sent", date(2026, 12, 4)),
        ("no_reply", 2, "done", "sent", date(2026, 12, 10)),
        ("no_reply", 3, "done", "sent", date(2026, 12, 16)),
        # The send after attempt 3 (max_attempts) asks a person to decide.
        ("final_review", 4, "open", None, date(2026, 12, 22)),
    ]
    assert all(r["original_due_date"] == r["due_date"] for r in rows)
    assert all(r["owner_user_id"] == world.member for r in rows)
    assert all(r["completed_at"] is not None for r in rows[:3])
    # Each send is recorded as the answer to the follow-up it closed.
    async with in_context(owner_conn, org_id=world.org):
        cur = await owner_conn.execute(
            "select fulfilled_follow_up_id, follow_up_processed_at is not null as processed"
            " from outreach_events where organization_id = %s order by occurred_at",
            (world.org,),
        )
        events = await cur.fetchall()
    assert [e["fulfilled_follow_up_id"] for e in events] == [None, *(r["id"] for r in rows[:3])]
    assert all(e["processed"] for e in events)


async def test_a_send_before_christmas_is_due_after_new_year(
    owner_conn: AppConnection, db: Database, world: World
) -> None:
    await sent(db, world, world.cilla, datetime(2026, 12, 23, 9, tzinfo=UTC))  # 10:00 local
    assert shape(await follow_ups(owner_conn, world.org, world.cilla)) == [
        ("no_reply", 1, "open", None, date(2027, 1, 4))
    ]


async def test_to_and_cc_recipients_and_applying_an_event_twice(
    owner_conn: AppConnection, db: Database, world: World
) -> None:
    to_anna = await mail_event(
        owner_conn, world, world.anna, "sent", MONDAY, recipient_role="to", external_ref="<m1>"
    )
    to_cilla = await mail_event(
        owner_conn, world, world.cilla, "sent", MONDAY, recipient_role="to", external_ref="<m1>"
    )
    cc_bo = await mail_event(
        owner_conn, world, world.bo, "sent", MONDAY, recipient_role="cc", external_ref="<m1>"
    )
    await set_rules(owner_conn, world.org, auto_create_for="all_sent_to_contacts")
    for event in (to_anna, to_cilla, cc_bo, to_anna, cc_bo):
        await apply(db, world, event)

    rows = await follow_ups(owner_conn, world.org)
    assert sorted(r["contact_id"] for r in rows) == sorted([world.anna, world.cilla])
    assert {r["trigger_event_id"] for r in rows} == {to_anna, to_cilla}


async def test_sends_straight_from_the_mailbox_follow_the_organizations_setting(
    owner_conn: AppConnection, db: Database, world: World
) -> None:
    # The default (crm_outreach): a message sent without a CRM draft starts nothing.
    await apply(db, world, await mail_event(owner_conn, world, world.cilla, "sent", MONDAY))
    assert await follow_ups(owner_conn, world.org) == []


async def test_a_late_send_after_a_reply_creates_nothing(
    owner_conn: AppConnection, db: Database, world: World
) -> None:
    await replied(db, world, world.cilla, MONDAY + timedelta(hours=3))
    await sent(db, world, world.cilla, MONDAY)
    assert await follow_ups(owner_conn, world.org) == []
    # A send after the reply starts a new sequence.
    await sent(db, world, world.cilla, MONDAY + timedelta(hours=4))
    assert shape(await follow_ups(owner_conn, world.org)) == [
        ("no_reply", 1, "open", None, date(2026, 12, 4))
    ]


# --- replies and signals ------------------------------------------------------------------


async def test_a_reply_closes_the_contacts_follow_up_and_a_colleagues_with_company_scope(
    owner_conn: AppConnection, db: Database, world: World
) -> None:
    await sent(db, world, world.anna, MONDAY)
    await sent(db, world, world.cilla, MONDAY)
    async with system_tx(db, world.org) as conn:
        manual = await engine._insert_follow_up(  # a member's own follow-up
            conn,
            world.org,
            contact_id=world.anna,
            company_id=world.company,
            deal_id=None,
            owner_user_id=world.member,
            kind="manual",
            attempt_number=None,
            due_date=date(2026, 12, 9),
            trigger_event_id=None,
            actor_user_id=world.member,
        )
    seen: list[ReplyReceived] = []

    async def hook(conn: Any, event: ReplyReceived) -> None:
        seen.append(event)

    on_reply_received(hook)
    try:
        # Bo is Anna's colleague: with the default company scope his reply answers hers.
        await replied(db, world, world.bo, MONDAY + timedelta(days=1))
    finally:
        remove_hook(hook)

    by_contact = {(r["contact_id"], r["kind"]): r for r in await follow_ups(owner_conn, world.org)}
    anna = by_contact[(world.anna, "no_reply")]
    assert (anna["status"], anna["resolution"]) == ("replied", "replied")
    assert by_contact[(world.cilla, "no_reply")]["status"] == "open"
    assert by_contact[(world.anna, "manual")]["status"] == "open"
    assert by_contact[(world.anna, "manual")]["id"] == manual
    assert seen == [
        ReplyReceived(
            world.org,
            anna["id"],
            world.member,
            world.bo,
            event_id=seen[0].event_id,
            actor_user_id=world.member,  # replied() records as the member
        )
    ]
    assert seen[0].event_id is not None


async def test_with_person_scope_only_the_contacts_own_reply_counts(
    owner_conn: AppConnection, db: Database, world: World
) -> None:
    await set_rules(owner_conn, world.org, reply_scope="person")
    await sent(db, world, world.anna, MONDAY)
    await replied(db, world, world.bo, MONDAY + timedelta(days=1))
    assert shape(await follow_ups(owner_conn, world.org))[0][2] == "open"
    await replied(db, world, world.anna, MONDAY + timedelta(days=1))
    assert shape(await follow_ups(owner_conn, world.org))[0][2:4] == ("replied", "replied")


async def test_a_reply_older_than_the_trigger_does_not_close(
    owner_conn: AppConnection, db: Database, world: World
) -> None:
    await sent(db, world, world.cilla, MONDAY)
    # Found late by sync: the reply is from the week before the outreach.
    await apply(
        db,
        world,
        await mail_event(owner_conn, world, world.cilla, "reply", MONDAY - timedelta(days=5)),
    )
    assert shape(await follow_ups(owner_conn, world.org))[0][2] == "open"


async def test_auto_replies_and_bounces_only_mark_the_follow_up(
    owner_conn: AppConnection, db: Database, world: World
) -> None:
    await sent(db, world, world.cilla, MONDAY)
    received = await mail_event(owner_conn, world, world.cilla, "received", MONDAY)
    await apply(db, world, received)
    [row] = await follow_ups(owner_conn, world.org)
    assert (row["status"], row["last_signal"]) == ("open", None)

    at = MONDAY + timedelta(hours=1)
    await apply(db, world, await mail_event(owner_conn, world, world.cilla, "auto_reply", at))
    [row] = await follow_ups(owner_conn, world.org)
    assert (row["status"], row["last_signal"], row["last_signal_at"]) == ("open", "auto_reply", at)

    await apply(
        db,
        world,
        await mail_event(owner_conn, world, world.cilla, "bounce", at + timedelta(hours=1)),
    )
    [row] = await follow_ups(owner_conn, world.org)
    assert (row["status"], row["last_signal"]) == ("open", "bounce")


# --- when nothing is created --------------------------------------------------------------


async def test_disabled_organizations_and_do_not_contact_create_nothing(
    owner_conn: AppConnection, db: Database, world: World
) -> None:
    async with in_context(owner_conn, org_id=world.org):
        await owner_conn.execute(
            "update people set do_not_contact = true where id = %s", (world.cilla,)
        )
    await sent(db, world, world.cilla, MONDAY)
    assert await follow_ups(owner_conn, world.org) == []

    await set_rules(owner_conn, world.org, auto_follow_up_enabled=False)
    await sent(db, world, world.anna, MONDAY)
    assert await follow_ups(owner_conn, world.org) == []
    # The outreach itself is still on record.
    async with in_context(owner_conn, org_id=world.org):
        cur = await owner_conn.execute(
            "select count(*) as n from outreach_events where organization_id = %s", (world.org,)
        )
        assert await cur.fetchone() == {"n": 2}


# --- owners -------------------------------------------------------------------------------


async def test_owner_chain(owner_conn: AppConnection, db: Database, world: World) -> None:
    async def owner_of(contact: uuid.UUID) -> uuid.UUID:
        rows = await follow_ups(owner_conn, world.org, contact)
        found: uuid.UUID = rows[-1]["owner_user_id"]
        return found

    # The sender, by default.
    await sent(db, world, world.anna, MONDAY, deal_id=world.deal)
    assert await owner_of(world.anna) == world.member

    # The sender has left: the deal's owner, then the contact's owner.
    async with in_context(owner_conn, org_id=world.org):
        await owner_conn.execute(
            "update memberships set status = 'deactivated' where organization_id = %s"
            " and user_id = %s",
            (world.org, world.member),
        )
    await sent(db, world, world.anna, MONDAY + timedelta(days=1), deal_id=world.deal)
    assert await owner_of(world.anna) == world.admin
    await sent(db, world, world.anna, MONDAY + timedelta(days=2))
    assert await owner_of(world.anna) == world.other_member
    # Nobody on the record: the organization's longest-standing admin.
    await sent(db, world, world.cilla, MONDAY)
    assert await owner_of(world.cilla) == world.admin

    # record_owner: the deal's owner before the (active) sender.
    await set_rules(owner_conn, world.org, default_owner="record_owner")
    await sent(db, world, world.bo, MONDAY, deal_id=world.deal, actor_user_id=world.other_member)
    assert await owner_of(world.bo) == world.admin


# --- final review, cancelling, voiding ----------------------------------------------------


async def test_close_and_continue_a_final_review(
    owner_conn: AppConnection, db: Database, world: World
) -> None:
    await set_rules(owner_conn, world.org, max_attempts=1)
    await sent(db, world, world.cilla, MONDAY)
    [first] = await follow_ups(owner_conn, world.org)
    async with system_tx(db, world.org) as conn:
        with pytest.raises(InvalidState):
            await engine.close_sequence(conn, world.org, first["id"], world.member)
    await sent(db, world, world.cilla, MONDAY + timedelta(days=4))
    review = (await follow_ups(owner_conn, world.org))[-1]
    assert (review["kind"], review["attempt_number"]) == ("final_review", 2)

    today = datetime(2026, 12, 14, 9, tzinfo=UTC)
    with clock.freeze(today):
        async with system_tx(db, world.org) as conn:
            created = await engine.continue_sequence(conn, world.org, review["id"], world.member)
    rows = await follow_ups(owner_conn, world.org)
    assert shape(rows)[1:] == [
        ("final_review", 2, "done", "manual_done", review["due_date"]),
        ("no_reply", 3, "open", None, date(2026, 12, 14)),
    ]
    assert rows[-1]["id"] == created

    await sent(db, world, world.cilla, today)
    review = (await follow_ups(owner_conn, world.org))[-1]
    async with system_tx(db, world.org) as conn:
        await engine.close_sequence(conn, world.org, review["id"], world.member)
    last = (await follow_ups(owner_conn, world.org))[-1]
    assert (last["status"], last["resolution"], last["completed_by_user_id"]) == (
        "done",
        "closed_no_reply",
        world.member,
    )


async def test_cancel_for_deal_and_for_contact(
    owner_conn: AppConnection, db: Database, world: World
) -> None:
    await sent(db, world, world.anna, MONDAY, deal_id=world.deal)
    await sent(db, world, world.cilla, MONDAY)
    async with system_tx(db, world.org) as conn:
        with pytest.raises(ValueError, match="does not cancel"):
            await engine.cancel_for_deal(conn, world.org, world.deal, "sent")
        assert await engine.cancel_for_deal(conn, world.org, world.deal, "stage_reached") == 1
        assert await engine.cancel_for_deal(conn, world.org, world.deal, "stage_reached") == 0
        assert await engine.cancel_for_contact(conn, world.org, world.cilla, "do_not_contact") == 1
    by_contact = {r["contact_id"]: r for r in await follow_ups(owner_conn, world.org)}
    assert (by_contact[world.anna]["status"], by_contact[world.anna]["resolution"]) == (
        "cancelled",
        "stage_reached",
    )
    assert by_contact[world.cilla]["resolution"] == "do_not_contact"


async def test_voiding_a_manual_send_cancels_what_it_started(
    owner_conn: AppConnection, db: Database, world: World
) -> None:
    event = await sent(db, world, world.cilla, MONDAY, channel="phone")
    synced = await mail_event(owner_conn, world, world.anna, "sent", MONDAY)
    async with system_tx(db, world.org) as conn:
        with pytest.raises(NotVoidable):
            await engine.void_outreach_event(conn, world.org, synced, world.member, "fel")
        await engine.void_outreach_event(conn, world.org, event, world.member, " Fel kontakt ")
        await engine.void_outreach_event(conn, world.org, event, world.member, "igen")
    [row] = await follow_ups(owner_conn, world.org)
    assert (row["status"], row["resolution"]) == ("cancelled", "cancelled_by_user")
    async with in_context(owner_conn, org_id=world.org):
        cur = await owner_conn.execute(
            "select voided_by_user_id, void_reason, voided_at is not null as voided"
            " from outreach_events where id = %s",
            (event,),
        )
        assert await cur.fetchone() == {
            "voided_by_user_id": world.member,
            "void_reason": "Fel kontakt",
            "voided": True,
        }
    # A voided event is ignored: applying it again, and as a "later reply" check.
    await apply(db, world, event)
    await sent(db, world, world.cilla, MONDAY + timedelta(days=1))
    assert shape(await follow_ups(owner_conn, world.org))[-1][:3] == ("no_reply", 1, "open")


# --- concurrency --------------------------------------------------------------------------


async def test_two_parallel_sends_leave_one_open_follow_up(
    owner_conn: AppConnection, db: Database, world: World
) -> None:
    first = await mail_event(
        owner_conn, world, world.cilla, "sent", MONDAY, email_draft_id=None, external_ref="<a>"
    )
    second = await mail_event(
        owner_conn, world, world.cilla, "sent", MONDAY + timedelta(minutes=1), external_ref="<b>"
    )
    await set_rules(owner_conn, world.org, auto_create_for="all_sent_to_contacts")

    await asyncio.gather(apply(db, world, first), apply(db, world, second))

    rows = await follow_ups(owner_conn, world.org)
    assert [r["status"] for r in rows].count("open") == 1
    assert sorted(r["attempt_number"] for r in rows) == [1, 2]


# --- history, hooks, handover -------------------------------------------------------------


async def test_history_names_the_actor_and_hooks_run_in_the_transaction(
    owner_conn: AppConnection, db: Database, world: World
) -> None:
    changed: list[tuple[uuid.UUID, uuid.UUID | None, uuid.UUID | None]] = []

    async def hook(conn: Any, org: uuid.UUID, contact: uuid.UUID | None, deal: Any) -> None:
        changed.append((org, contact, deal))

    on_follow_up_changed(hook)
    try:
        # A member logs a call in a request; the worker applies a reply.
        ctx = make_ctx(db, world.org, world.member)
        async with org_tx(ctx, audit=False) as conn:
            await engine.record_outreach_sent(
                conn,
                world.org,
                contact_id=world.cilla,
                occurred_at=MONDAY,
                actor_user_id=world.member,
                channel="phone",
                deal_id=world.deal,
            )
        await apply(
            db,
            world,
            await mail_event(owner_conn, world, world.cilla, "reply", MONDAY + timedelta(hours=2)),
        )
    finally:
        remove_hook(hook)

    assert changed == [(world.org, world.cilla, world.deal)] * 2
    [row] = await follow_ups(owner_conn, world.org)
    async with in_context(owner_conn, org_id=world.org):
        cur = await owner_conn.execute(
            "select action, field, actor_type, actor_user_id, new_value from record_events"
            " where organization_id = %s and entity_type = 'follow_up' and entity_id = %s"
            " and (field is null or field = 'status') order by occurred_at",
            (world.org, row["id"]),
        )
        history = await cur.fetchall()
    assert [(h["action"], h["field"], h["actor_type"], h["actor_user_id"]) for h in history] == [
        ("created", None, "user", world.member),
        ("updated", "status", "system", None),
    ]
    assert history[1]["new_value"] == "replied"


async def test_handover_counts_and_moves_open_follow_ups(
    owner_conn: AppConnection, db: Database, world: World
) -> None:
    await sent(db, world, world.cilla, MONDAY)
    await sent(db, world, world.anna, MONDAY)
    await replied(db, world, world.anna, MONDAY + timedelta(hours=1))
    rows = await follow_ups(owner_conn, world.org)
    open_one = next(r for r in rows if r["status"] == "open")
    closed = next(r for r in rows if r["status"] == "replied")

    ctx = make_ctx(db, world.org, world.admin)
    async with org_tx(ctx, source="handover", audit=False) as conn:
        preview = await handover.preview(conn, ctx, world.member)
        listed = next(p for p in preview if p.entity_type == "follow_up")
        # One open follow-up; the replied one stays with whoever handled it.
        assert listed.ids == [open_one["id"]]
        summary = await handover.hand_over(
            conn,
            ctx,
            from_user_id=world.member,
            to_user_id=world.other_member,
            records={"follow_up": [open_one["id"], closed["id"]]},
        )
    assert (summary.counts, summary.skipped) == ({"follow_up": 1}, 1)

    owners = {r["id"]: r["owner_user_id"] for r in await follow_ups(owner_conn, world.org)}
    assert owners == {open_one["id"]: world.other_member, closed["id"]: world.member}
    async with in_context(owner_conn, org_id=world.org):
        cur = await owner_conn.execute(
            "select actor_user_id, source from record_events where entity_id = %s"
            " and field = 'owner_user_id'",
            (open_one["id"],),
        )
        assert await cur.fetchall() == [{"actor_user_id": world.admin, "source": "handover"}]


# --- other organizations ------------------------------------------------------------------


async def test_ids_of_another_organization_are_refused_and_nothing_is_written(
    owner_conn: AppConnection, db: Database, world: World
) -> None:
    other = await build_world(owner_conn, "En annan organisation AB")
    await sent(db, other, other.cilla, MONDAY)
    [theirs] = await follow_ups(owner_conn, other.org)
    their_event = theirs["trigger_event_id"]

    async def refused(call: Any) -> None:
        with pytest.raises(NotInOrganization):
            async with system_tx(db, world.org) as conn:
                await call(conn)

    await refused(
        lambda c: engine.record_outreach_sent(
            c, world.org, contact_id=other.cilla, occurred_at=MONDAY, actor_user_id=world.member
        )
    )
    await refused(
        lambda c: engine.record_outreach_sent(
            c,
            world.org,
            contact_id=world.cilla,
            deal_id=other.deal,
            occurred_at=MONDAY,
            actor_user_id=world.member,
        )
    )
    await refused(
        lambda c: engine.record_outreach_sent(
            c,
            world.org,
            contact_id=world.cilla,
            occurred_at=MONDAY,
            actor_user_id=world.member,
            fulfilled_follow_up_id=theirs["id"],
        )
    )
    await refused(
        lambda c: engine.record_reply(
            c, world.org, contact_id=other.cilla, occurred_at=MONDAY, actor_user_id=world.member
        )
    )
    await refused(lambda c: engine.apply_outreach_event(c, world.org, their_event))
    await refused(lambda c: engine.void_outreach_event(c, world.org, their_event, world.member, ""))
    await refused(lambda c: engine.close_sequence(c, world.org, theirs["id"], world.member))
    await refused(lambda c: engine.continue_sequence(c, world.org, theirs["id"], world.member))
    await refused(lambda c: engine.cancel_for_deal(c, world.org, other.deal, "stage_reached"))
    await refused(lambda c: engine.cancel_for_contact(c, world.org, other.cilla, "do_not_contact"))
    await refused(lambda c: engine.reassign_contact(c, world.org, other.cilla, world.cilla))
    await refused(lambda c: engine.reassign_contact(c, world.org, world.cilla, other.cilla))

    # Naming the right organization but running in the wrong one is stopped by RLS too.
    with pytest.raises(NotInOrganization):
        async with system_tx(db, world.org) as conn:
            await engine.apply_outreach_event(conn, other.org, their_event)

    assert await follow_ups(owner_conn, world.org) == []
    async with in_context(owner_conn, org_id=world.org):
        cur = await owner_conn.execute(
            "select count(*) as n from outreach_events where organization_id = %s", (world.org,)
        )
        assert await cur.fetchone() == {"n": 0}
    [still] = await follow_ups(owner_conn, other.org)
    assert (still["status"], still["updated_at"]) == (theirs["status"], theirs["updated_at"])


# --- merge and erasure --------------------------------------------------------------------


async def test_reassign_contact_keeps_the_follow_up_due_first(
    owner_conn: AppConnection, db: Database, world: World
) -> None:
    await set_rules(owner_conn, world.org, reply_scope="person")
    await sent(db, world, world.anna, MONDAY + timedelta(days=2))
    await sent(db, world, world.bo, MONDAY)
    async with system_tx(db, world.org) as conn:
        moved = await engine.reassign_contact(conn, world.org, world.anna, world.bo, world.admin)

    rows = await follow_ups(owner_conn, world.org)
    assert {r["contact_id"] for r in rows} == {world.bo}
    assert sorted((r["status"], r["resolution"], r["due_date"]) for r in rows) == [
        ("cancelled", "cancelled_by_user", date(2026, 12, 8)),
        ("open", None, date(2026, 12, 4)),
    ]
    assert sorted((m["table"], m["column"], m["from_id"]) for m in moved) == [
        ("follow_ups", "contact_id", str(world.anna)),
        ("outreach_events", "contact_id", str(world.anna)),
    ]
