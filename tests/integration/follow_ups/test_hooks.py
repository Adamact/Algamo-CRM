"""What stops the chasing besides a reply (#89): a deal that reaches a stop stage or is won
or lost, and a contact marked "Kontakta inte". Fictional data, real Postgres."""

import uuid
from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any

import pytest

from crm.core.db import Database
from crm.kunder import deals as deal_service
from crm.privacy.contacts import update_contact_privacy
from crm.tenant.tx import org_tx
from crm.timeline.sources import SourceQuery
from integration.conftest import AppConnection, HarnessDatabase
from integration.tenancy import in_context
from integration.test_tenant_tx import make_ctx

from .test_engine import MONDAY, World, build_world, follow_ups, sent

pytestmark = pytest.mark.integration


@pytest.fixture
async def db(test_database: HarnessDatabase) -> AsyncIterator[Database]:
    database = Database(test_database.app_url)
    await database.open()
    try:
        yield database
    finally:
        await database.close()


@pytest.fixture
async def worlds(owner_conn: AppConnection) -> tuple[World, World]:
    return await build_world(owner_conn), await build_world(owner_conn, "Annan Förening")


async def _stage(
    owner: AppConnection, w: World, key: str, name: str, category: str, position: int
) -> uuid.UUID:
    async with in_context(owner, org_id=w.org):
        cur = await owner.execute(
            "insert into pipeline_stages (organization_id, pipeline_id, key, name, category,"
            " position) select organization_id, pipeline_id, %s, %s, %s, %s from deals"
            " where id = %s returning id",
            (key, name, category, position, w.deal),
        )
        row = await cur.fetchone()
    assert row is not None
    stage: uuid.UUID = row["id"]
    return stage


async def _stop_stage(owner: AppConnection, w: World, stage: uuid.UUID) -> None:
    async with in_context(owner, org_id=w.org):
        await owner.execute(
            "insert into org_follow_up_stop_stages (organization_id, stage_id) values (%s, %s)",
            (w.org, stage),
        )


async def _move(db: Database, w: World, stage: uuid.UUID) -> None:
    ctx = make_ctx(db, w.org, w.admin)
    async with org_tx(ctx, audit=False) as conn:
        current = await deal_service.get_deal_row(conn, ctx, w.deal)
        await deal_service.move_deal_to_stage(
            conn, ctx, w.deal, stage, expected_updated_at=current["updated_at"]
        )


async def _closed_entries(db: Database, w: World, entity: str, record: uuid.UUID) -> list[Any]:
    from crm.follow_ups.timeline import load_follow_up_entries

    ctx = make_ctx(db, w.org, w.admin)
    async with org_tx(ctx, audit=False) as conn:
        items = await load_follow_up_entries(
            SourceQuery(
                conn=conn,
                organization_id=w.org,
                entity_type=entity,
                entity_id=record,
                limit=50,
                before=None,
            )
        )
    return [i.payload for i in items if i.payload["event"] == "closed"]


async def test_a_stop_stage_cancels_the_deals_follow_ups_and_moving_back_reopens_nothing(
    owner_conn: AppConnection, db: Database, worlds: tuple[World, World]
) -> None:
    w, other = worlds
    first_stage = await _stage(owner_conn, w, "kontaktad", "Kontaktad", "open", 1)
    meeting = await _stage(owner_conn, w, "mote", "Möte bokat", "open", 2)
    await _stop_stage(owner_conn, w, meeting)
    await sent(db, w, w.cilla, MONDAY, deal_id=w.deal)
    await sent(db, w, w.anna, MONDAY)  # not about the deal
    await sent(db, other, other.cilla, MONDAY, deal_id=other.deal)

    # An ordinary open stage changes nothing.
    await _move(db, w, first_stage)
    assert {f["status"] for f in await follow_ups(owner_conn, w.org)} == {"open"}

    await _move(db, w, meeting)
    by_contact = {f["contact_id"]: f for f in await follow_ups(owner_conn, w.org)}
    stopped = by_contact[w.cilla]
    assert (stopped["status"], stopped["resolution"]) == ("cancelled", "stage_reached")
    assert stopped["completed_by_user_id"] == w.admin
    assert by_contact[w.anna]["status"] == "open"
    # The other organization's deal and follow-ups are untouched.
    assert [f["status"] for f in await follow_ups(owner_conn, other.org)] == ["open"]

    # History records who stopped it; the timeline names the stage.
    async with in_context(owner_conn, org_id=w.org):
        cur = await owner_conn.execute(
            "select new_value, actor_user_id from record_events where entity_type = 'follow_up'"
            " and entity_id = %s and field = 'resolution'",
            (stopped["id"],),
        )
        assert await cur.fetchall() == [{"new_value": "stage_reached", "actor_user_id": w.admin}]
    (entry,) = await _closed_entries(db, w, "deal", w.deal)
    assert (entry["resolution"], entry["stage"]) == ("stage_reached", "Möte bokat")
    # A stage an admin made has no system key: its own name shows (#134).
    assert entry["stage_system_key"] is None
    (on_contact,) = await _closed_entries(db, w, "person", w.cilla)
    assert on_contact["stage"] == "Möte bokat"

    # Back to an earlier stage: nothing reopens.
    await _move(db, w, first_stage)
    assert by_contact[w.cilla]["id"] in {
        f["id"] for f in await follow_ups(owner_conn, w.org) if f["status"] == "cancelled"
    }
    assert sum(f["status"] == "open" for f in await follow_ups(owner_conn, w.org)) == 1


@pytest.mark.parametrize(("category", "name"), [("won", "Vunnen"), ("lost", "Förlorad")])
async def test_a_won_or_lost_deal_stops_follow_ups_triggered_for_it(
    owner_conn: AppConnection,
    db: Database,
    worlds: tuple[World, World],
    category: str,
    name: str,
) -> None:
    w, _ = worlds
    closed = await _stage(owner_conn, w, category, name, category, 9)
    # The follow-up names no deal itself, but the outreach that started it did.
    await sent(db, w, w.cilla, MONDAY, deal_id=w.deal)
    async with in_context(owner_conn, org_id=w.org):
        await owner_conn.execute(
            "update follow_ups set deal_id = null where organization_id = %s", (w.org,)
        )
    await _move(db, w, closed)
    (follow_up,) = await follow_ups(owner_conn, w.org)
    assert (follow_up["status"], follow_up["resolution"]) == ("cancelled", "stage_reached")
    (entry,) = await _closed_entries(db, w, "person", w.cilla)
    assert entry["stage"] == name


async def test_kontakta_inte_cancels_the_contacts_open_follow_ups(
    owner_conn: AppConnection, db: Database, worlds: tuple[World, World]
) -> None:
    w, other = worlds
    await sent(db, w, w.cilla, MONDAY)
    await sent(db, w, w.anna, MONDAY)
    await sent(db, other, other.cilla, MONDAY)

    ctx = make_ctx(db, w.org, w.member)
    async with org_tx(ctx, audit=False) as conn:
        await update_contact_privacy(conn, ctx, w.cilla, {"do_not_contact": True})

    by_contact = {f["contact_id"]: f for f in await follow_ups(owner_conn, w.org)}
    cancelled = by_contact[w.cilla]
    assert (cancelled["status"], cancelled["resolution"]) == ("cancelled", "do_not_contact")
    assert cancelled["completed_by_user_id"] == w.member
    assert by_contact[w.anna]["status"] == "open"
    assert [f["status"] for f in await follow_ups(owner_conn, other.org)] == ["open"]
    (entry,) = await _closed_entries(db, w, "person", w.cilla)
    assert entry["resolution"] == "do_not_contact" and entry["stage"] is None

    # A later send to the contact starts nothing.
    await sent(db, w, w.cilla, MONDAY + timedelta(days=1))
    assert [f["status"] for f in await follow_ups(owner_conn, w.org, w.cilla)] == ["cancelled"]
