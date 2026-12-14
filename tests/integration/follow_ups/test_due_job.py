"""The due-date job and recomputing after a settings change (#88)."""

import asyncio
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, timedelta
from typing import Any

import httpx
import pytest

from crm.core import clock
from crm.core.db import Database
from crm.follow_ups import actions, engine, recompute
from crm.tenant.tx import system_tx
from crm.worker.jobs.follow_ups import compute_follow_up_due, compute_follow_up_due_sweep
from integration.conftest import AppConnection, HarnessDatabase
from integration.follow_ups.test_engine import (
    World,
    build_world,
    follow_ups,
    mail_event,
    sent,
    set_rules,
)
from integration.follow_ups.test_outreach_log_api import as_user, slug_of
from integration.tenancy import in_context

pytestmark = pytest.mark.integration

MONDAY = datetime(2026, 11, 30, 8, 0, tzinfo=UTC)
# 23 December 2026, 10:00 in Stockholm: due 4 January with the default calendar.
BEFORE_CHRISTMAS = datetime(2026, 12, 23, 9, 0, tzinfo=UTC)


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


async def set_afton(owner: AppConnection, org: uuid.UUID, afton: str, rule: str) -> None:
    async with in_context(owner, org_id=org):
        await owner.execute(
            "insert into org_calendar_settings (id, organization_id) values (%s, %s)"
            " on conflict (organization_id) do nothing",
            (org, org),
        )
        await owner.execute(
            "update org_calendar_settings set afton_rules = afton_rules || jsonb_build_object("
            "%s::text, %s::text) where organization_id = %s",
            (afton, rule, org),
        )


async def run(db: Database, org: uuid.UUID) -> dict[str, int]:
    result: dict[str, int] = await compute_follow_up_due({"db": db}, org_id=str(org))
    return result


async def test_the_job_applies_events_the_engine_never_saw_exactly_once(
    owner_conn: AppConnection, db: Database, world: World
) -> None:
    # As after a mailbox sync whose call to the engine failed: rows, nothing applied.
    draft_like = {"external_ref": "<m1>"}
    await mail_event(owner_conn, world, world.cilla, "sent", MONDAY, **draft_like)
    await mail_event(owner_conn, world, world.anna, "sent", MONDAY, external_ref="<m2>")
    async with in_context(owner_conn, org_id=world.org):
        await owner_conn.execute(
            "insert into org_follow_up_settings (id, organization_id, auto_create_for)"
            " values (%s, %s, 'all_sent_to_contacts')",
            (world.org, world.org),
        )

    # Two overlapping runs: the per-organization lock makes the second find nothing to do.
    first, second = await asyncio.gather(run(db, world.org), run(db, world.org))
    assert sorted([first["events_applied"], second["events_applied"]]) == [0, 2]
    assert (await run(db, world.org))["events_applied"] == 0

    rows = await follow_ups(owner_conn, world.org)
    assert sorted(r["contact_id"] for r in rows) == sorted([world.cilla, world.anna])
    assert {r["status"] for r in rows} == {"open"}
    async with in_context(owner_conn, org_id=world.org):
        cur = await owner_conn.execute(
            "select distinct actor_type from record_events where organization_id = %s"
            " and entity_type = 'follow_up'",
            (world.org,),
        )
        assert await cur.fetchall() == [{"actor_type": "system"}]


async def test_recompute_after_nyarsafton_becomes_a_working_day(
    client: httpx.AsyncClient,
    owner_conn: AppConnection,
    app_conn: AppConnection,
    db: Database,
    world: World,
) -> None:
    slug = await slug_of(owner_conn, world.org)
    await sent(db, world, world.cilla, BEFORE_CHRISTMAS)
    await sent(db, world, world.anna, BEFORE_CHRISTMAS)
    await sent(db, world, world.bo, MONDAY)  # due 4 December: unaffected
    async with in_context(owner_conn, org_id=world.org):
        await owner_conn.execute(
            "update follow_ups set manually_rescheduled = true where contact_id = %s",
            (world.anna,),
        )
    by_contact = {r["contact_id"]: r for r in await follow_ups(owner_conn, world.org)}
    assert by_contact[world.cilla]["due_date"] == date(2027, 1, 4)

    await as_user(app_conn, client, world.admin)
    base = f"/api/o/{slug}/follow-ups/recompute"
    assert (await client.get(f"{base}/preview")).json() == {"count": 0}
    await set_afton(owner_conn, world.org, "nyarsafton", "working")
    assert (await client.get(f"{base}/preview")).json() == {"count": 1}

    # "Nej, gäller bara nya": nothing is called and nothing changes.
    assert (await run(db, world.org))["recomputed"] == 0
    assert (await follow_ups(owner_conn, world.org, world.cilla))[0]["due_date"] == date(2027, 1, 4)

    started = (await client.post(base)).json()
    assert started["flagged"] == 1
    batch = started["batch_id"]
    assert (await client.get(f"{base}/status?batch_id={batch}")).json() == {
        "done": False,
        "changed": 0,
    }

    assert (await run(db, world.org))["recomputed"] == 1
    assert (await client.get(f"{base}/status?batch_id={batch}")).json() == {
        "done": True,
        "changed": 1,
    }
    assert (await client.get(f"{base}/preview")).json() == {"count": 0}

    by_contact = {r["contact_id"]: r for r in await follow_ups(owner_conn, world.org)}
    moved = by_contact[world.cilla]
    assert (moved["due_date"], moved["original_due_date"], moved["needs_recompute"]) == (
        date(2026, 12, 31),
        date(2027, 1, 4),
        False,
    )
    # Moved by hand: stays. Not affected by the change: stays.
    assert by_contact[world.anna]["due_date"] == date(2027, 1, 4)
    assert by_contact[world.bo]["due_date"] == date(2026, 12, 4)
    assert by_contact[world.anna]["recompute_batch_id"] is None

    async with in_context(owner_conn, org_id=world.org):
        cur = await owner_conn.execute(
            "select field, old_value, new_value, actor_type from record_events"
            " where entity_id = %s and field in ('due_date', 'recompute_batch_id')"
            " order by occurred_at, field",
            (moved["id"],),
        )
        history = await cur.fetchall()
        cur = await owner_conn.execute(
            "select actor_type, metadata from audit_log where organization_id = %s"
            " and action = 'follow_up.recomputed'",
            (world.org,),
        )
        audit = await cur.fetchall()
    assert history == [
        {
            "field": "recompute_batch_id",
            "old_value": None,
            "new_value": batch,
            "actor_type": "user",
        },
        {
            "field": "due_date",
            "old_value": "2027-01-04",
            "new_value": "2026-12-31",
            "actor_type": "system",
        },
    ]
    assert audit == [{"actor_type": "system", "metadata": {"batch_id": batch, "changed": 1}}]


async def test_recompute_leaves_skipped_and_continued_attempts_where_they_are(
    owner_conn: AppConnection, db: Database, world: World
) -> None:
    # Hoppa över and Fortsätt date the next attempt from the day the member acted, not from
    # the send that started the sequence; Räkna om moved them back into the past (#397).
    await set_rules(owner_conn, world.org, max_attempts=1)
    await sent(db, world, world.cilla, MONDAY)
    await sent(db, world, world.anna, MONDAY)
    await sent(db, world, world.anna, MONDAY + timedelta(days=4))  # a final review
    await sent(db, world, world.bo, MONDAY)
    [to_skip] = await follow_ups(owner_conn, world.org, world.cilla)
    review = (await follow_ups(owner_conn, world.org, world.anna))[-1]
    assert review["kind"] == "final_review"

    today = datetime(2026, 12, 14, 9, tzinfo=UTC)
    with clock.freeze(today):
        async with system_tx(db, world.org) as conn:
            skipped = await actions.skip(
                conn,
                world.org,
                to_skip["id"],
                actor_user_id=world.member,
                expected_updated_at=None,
                mode="next_attempt",
            )
            continued = await engine.continue_sequence(conn, world.org, review["id"], world.member)
    assert skipped.created is not None
    next_attempt = skipped.created["id"]
    dates = {r["id"]: r["due_date"] for r in await follow_ups(owner_conn, world.org)}
    assert (dates[next_attempt], dates[continued]) == (date(2026, 12, 18), date(2026, 12, 14))

    async with system_tx(db, world.org) as conn:
        assert await recompute.preview_count(conn, world.org) == 0
    # An ordinary attempt whose date is off still moves; the two above stay.
    [bo] = await follow_ups(owner_conn, world.org, world.bo)
    async with in_context(owner_conn, org_id=world.org):
        await owner_conn.execute(
            "update follow_ups set due_date = %s where id = %s", (date(2026, 12, 24), bo["id"])
        )
    async with system_tx(db, world.org) as conn:
        assert await recompute.preview_count(conn, world.org) == 1
        await recompute.flag_for_recompute(conn, world.org, world.admin)
    assert (await run(db, world.org))["recomputed"] == 1

    after = {r["id"]: r["due_date"] for r in await follow_ups(owner_conn, world.org)}
    assert after[bo["id"]] == bo["due_date"]
    assert (after[next_attempt], after[continued]) == (date(2026, 12, 18), date(2026, 12, 14))


async def test_recompute_is_for_admins_and_stays_in_the_organization(
    client: httpx.AsyncClient,
    owner_conn: AppConnection,
    app_conn: AppConnection,
    db: Database,
    world: World,
) -> None:
    other = await build_world(owner_conn, "En annan organisation AB")
    for w in (world, other):
        await sent(db, w, w.cilla, BEFORE_CHRISTMAS)
        await set_afton(owner_conn, w.org, "nyarsafton", "working")
    slug = await slug_of(owner_conn, world.org)
    base = f"/api/o/{slug}/follow-ups/recompute"

    await as_user(app_conn, client, world.member)
    assert (await client.get(f"{base}/preview")).status_code == 403
    assert (await client.post(base)).status_code == 403

    await as_user(app_conn, client, world.admin)
    started = (await client.post(base)).json()
    assert started["flagged"] == 1
    await run(db, world.org)

    # The other organization's follow-up was neither flagged nor moved, and its admin
    # cannot see this batch.
    [theirs] = await follow_ups(owner_conn, other.org)
    assert (theirs["due_date"], theirs["needs_recompute"]) == (date(2027, 1, 4), False)
    await as_user(app_conn, client, other.admin)
    other_slug = await slug_of(owner_conn, other.org)
    status = await client.get(
        f"/api/o/{other_slug}/follow-ups/recompute/status?batch_id={started['batch_id']}"
    )
    assert status.json() == {"done": False, "changed": 0}


async def test_the_sweep_runs_every_organization_and_records_its_heartbeat(
    owner_conn: AppConnection, db: Database, world: World
) -> None:
    other = await build_world(owner_conn, "En annan organisation AB")
    for w in (world, other):
        async with in_context(owner_conn, org_id=w.org):
            await owner_conn.execute(
                "insert into org_follow_up_settings (id, organization_id, auto_create_for)"
                " values (%s, %s, 'all_sent_to_contacts')",
                (w.org, w.org),
            )
        await mail_event(owner_conn, w, w.cilla, "sent", MONDAY)

    with clock.freeze(MONDAY):
        result: dict[str, Any] = await compute_follow_up_due_sweep({"db": db})

    assert result["organizations"] >= 2 and result["events_applied"] >= 2
    for w in (world, other):
        [row] = await follow_ups(owner_conn, w.org)
        assert (row["contact_id"], row["due_date"]) == (w.cilla, date(2026, 12, 4))
    cur = await owner_conn.execute(
        "select expected_interval_minutes, last_succeeded_at is not null as ok"
        " from job_heartbeats where job_name = 'followup_due'"
    )
    assert await cur.fetchone() == {"expected_interval_minutes": 10, "ok": True}
