"""Nästa uppföljning (#93): `next_follow_up_date` on contacts and deals is the earliest due
date of their open follow-ups, kept by a trigger on follow_ups in the same transaction as
every change; it filters and sorts like any date field, and setting it is a manual
follow-up."""

import json
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, timedelta
from typing import Any

import httpx
import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from crm.core import clock
from crm.core.db import Database
from crm.follow_ups import actions, engine
from crm.follow_ups.models import EngineError, InvalidState
from crm.tenant.tx import system_tx
from integration.conftest import AppConnection, HarnessDatabase
from integration.follow_ups.test_engine import World, build_world
from integration.follow_ups.test_outreach_log_api import as_user, slug_of, timeline
from integration.tenancy import in_context

pytestmark = pytest.mark.integration

# Monday 30 November 2026, 09:00 in Stockholm.
MONDAY = datetime(2026, 11, 30, 8, 0, tzinfo=UTC)
TODAY = date(2026, 11, 30)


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


async def _dates(owner: AppConnection, w: World) -> dict[str, date | None]:
    async with in_context(owner, org_id=w.org):
        cur = await owner.execute(
            "select id, next_follow_up_date from people where organization_id = %s"
            " union all select id, next_follow_up_date from deals where organization_id = %s",
            (w.org, w.org),
        )
        found = {row["id"]: row["next_follow_up_date"] for row in await cur.fetchall()}
    return {
        "anna": found[w.anna],
        "cilla": found[w.cilla],
        "deal": found[w.deal],
    }


async def _expected(owner: AppConnection, w: World) -> dict[str, date | None]:
    """The minimum open due date, computed from follow_ups directly."""
    async with in_context(owner, org_id=w.org):

        async def earliest(column: str, record: uuid.UUID) -> date | None:
            cur = await owner.execute(
                f"select min(due_date) as due from follow_ups where organization_id = %s"  # noqa: S608
                f" and {column} = %s and status = 'open' and deleted_at is null",
                (w.org, record),
            )
            row = await cur.fetchone()
            return row["due"] if row else None

        return {
            "anna": await earliest("contact_id", w.anna),
            "cilla": await earliest("contact_id", w.cilla),
            "deal": await earliest("deal_id", w.deal),
        }


async def _manual(
    db: Database, w: World, *, contact: uuid.UUID | None, deal: uuid.UUID | None, due: date
) -> dict[str, Any]:
    with clock.freeze(MONDAY):
        async with system_tx(db, w.org) as conn:
            result = await actions.create_manual(
                conn, w.org, actor_user_id=w.member, contact_id=contact, deal_id=deal, due_date=due
            )
    return result.follow_up


async def test_the_date_follows_creates_snoozes_and_cancels(
    db: Database, owner_conn: AppConnection, world: World
) -> None:
    w = world
    assert await _dates(owner_conn, w) == {"anna": None, "cilla": None, "deal": None}
    later = await _manual(db, w, contact=w.cilla, deal=None, due=date(2026, 12, 15))
    assert (await _dates(owner_conn, w))["cilla"] == date(2026, 12, 15)
    # A follow-up on a contact and a deal counts for both.
    both = await _manual(db, w, contact=w.cilla, deal=w.deal, due=date(2026, 12, 4))
    assert await _dates(owner_conn, w) == {
        "anna": None,
        "cilla": date(2026, 12, 4),
        "deal": date(2026, 12, 4),
    }
    with clock.freeze(MONDAY):
        async with system_tx(db, w.org) as conn:
            await actions.snooze(
                conn,
                w.org,
                both["id"],
                actor_user_id=w.member,
                expected_updated_at=None,
                to=date(2026, 12, 18),
            )
    assert await _dates(owner_conn, w) == {
        "anna": None,
        "cilla": date(2026, 12, 15),
        "deal": date(2026, 12, 18),
    }
    with clock.freeze(MONDAY):
        async with system_tx(db, w.org) as conn:
            for follow_up in (later, both):
                await actions.cancel(
                    conn, w.org, follow_up["id"], actor_user_id=w.member, expected_updated_at=None
                )
    assert await _dates(owner_conn, w) == {"anna": None, "cilla": None, "deal": None}


async def test_no_history_row_and_no_stale_write_for_the_column(
    db: Database, owner_conn: AppConnection, world: World
) -> None:
    w = world
    async with in_context(owner_conn, org_id=w.org):
        cur = await owner_conn.execute(
            "select updated_at from people where id = %s union all"
            " select updated_at from deals where id = %s",
            (w.cilla, w.deal),
        )
        before = [row["updated_at"] for row in await cur.fetchall()]
    await _manual(db, w, contact=w.cilla, deal=w.deal, due=date(2026, 12, 4))
    async with in_context(owner_conn, org_id=w.org):
        cur = await owner_conn.execute(
            "select count(*) as n from record_events where organization_id = %s"
            " and field = 'next_follow_up_date'",
            (w.org,),
        )
        assert (await cur.fetchone() or {})["n"] == 0
        # updated_at is the stale-write token of the contact and the deal: a follow-up
        # change must not make a member's open edit a conflict.
        cur = await owner_conn.execute(
            "select updated_at from people where id = %s union all"
            " select updated_at from deals where id = %s",
            (w.cilla, w.deal),
        )
        assert [row["updated_at"] for row in await cur.fetchall()] == before
    assert (await _dates(owner_conn, w))["deal"] == date(2026, 12, 4)


async def test_a_moved_follow_up_leaves_the_old_contact_and_a_hard_delete_clears(
    db: Database, owner_conn: AppConnection, world: World
) -> None:
    """A merge and its undo re-point follow-ups (#62); a GDPR erasure deletes them (#116).
    Both bypass the engine, and the trigger still keeps the dates."""
    w = world
    follow_up = await _manual(db, w, contact=w.cilla, deal=w.deal, due=date(2026, 12, 7))
    async with system_tx(db, w.org) as conn:
        # What an undo of a merge does: point the row back with a plain update.
        await conn.execute(
            "update follow_ups set contact_id = %s where organization_id = %s and id = %s",
            (w.anna, w.org, follow_up["id"]),
        )
    assert await _dates(owner_conn, w) == {
        "anna": date(2026, 12, 7),
        "cilla": None,
        "deal": date(2026, 12, 7),
    }
    async with system_tx(db, w.org) as conn:
        await conn.execute(
            "update follow_ups set deleted_at = now() where organization_id = %s and id = %s",
            (w.org, follow_up["id"]),
        )
    assert await _dates(owner_conn, w) == {"anna": None, "cilla": None, "deal": None}


# --- the property: the column is always the minimum open due date ---------------------

STEP = st.one_of(
    st.tuples(
        st.just("create"),
        st.sampled_from(["anna", "cilla", "deal", "cilla+deal", "anna+deal"]),
        st.integers(0, 40),
    ),
    st.tuples(st.just("snooze"), st.integers(0, 20), st.integers(0, 40)),
    st.tuples(st.just("cancel"), st.integers(0, 20), st.just(0)),
    st.tuples(st.just("complete"), st.integers(0, 20), st.just(0)),
    st.tuples(st.just("outreach"), st.sampled_from(["anna", "cilla"]), st.just(0)),
    st.tuples(st.just("reply"), st.sampled_from(["anna", "cilla"]), st.just(0)),
    st.tuples(st.just("stop_deal"), st.just(0), st.just(0)),
)


async def _open(db: Database, w: World) -> list[dict[str, Any]]:
    async with system_tx(db, w.org) as conn:
        cur = await conn.execute(
            "select * from follow_ups where organization_id = %s and status = 'open'"
            " and deleted_at is null order by created_at, id",
            (w.org,),
        )
        return list(await cur.fetchall())


async def _step(db: Database, w: World, step: tuple[str, Any, int]) -> None:
    name, arg, days = step
    records = {"anna": w.anna, "cilla": w.cilla, "deal": w.deal}
    with clock.freeze(MONDAY):
        if name == "create":
            parts = str(arg).split("+")
            contact = next((records[p] for p in parts if p != "deal"), None)
            deal = w.deal if "deal" in parts else None
            await _manual(db, w, contact=contact, deal=deal, due=TODAY + timedelta(days=days))
            return
        if name in ("outreach", "reply"):
            async with system_tx(db, w.org) as conn:
                record = engine.record_outreach_sent if name == "outreach" else engine.record_reply
                await record(
                    conn,
                    w.org,
                    contact_id=records[str(arg)],
                    occurred_at=MONDAY,
                    actor_user_id=w.member,
                )
            return
        if name == "stop_deal":
            async with system_tx(db, w.org) as conn:
                await engine.cancel_for_deal(conn, w.org, w.deal, "stage_reached", w.member)
            return
        rows = await _open(db, w)
        if not rows:
            return
        row = rows[int(arg) % len(rows)]
        async with system_tx(db, w.org) as conn:
            try:
                if name == "snooze":
                    await actions.snooze(
                        conn,
                        w.org,
                        row["id"],
                        actor_user_id=w.member,
                        expected_updated_at=None,
                        to=TODAY + timedelta(days=days),
                        confirm_non_working=True,
                    )
                elif name == "cancel":
                    await actions.cancel(
                        conn, w.org, row["id"], actor_user_id=w.member, expected_updated_at=None
                    )
                else:
                    await actions.complete(
                        conn, w.org, row["id"], actor_user_id=w.member, expected_updated_at=None
                    )
            except (EngineError, InvalidState):
                # Not allowed for this follow-up (e.g. cancelling an automatic one).
                return


@settings(
    max_examples=15,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
)
@given(steps=st.lists(STEP, min_size=1, max_size=8))
async def test_the_column_always_equals_the_earliest_open_due_date(
    db: Database, owner_conn: AppConnection, world: World, steps: list[tuple[str, Any, int]]
) -> None:
    # The world is shared by the examples: the property holds from any starting state.
    for step in steps:
        await _step(db, world, step)
        assert await _dates(owner_conn, world) == await _expected(owner_conn, world), step


# --- the API: filters, sort, record pages and the timeline ------------------------------


async def _list(
    client: httpx.AsyncClient, slug: str, entity: str, *filters: dict[str, Any], **params: Any
) -> list[str]:
    response = await client.get(
        f"/api/o/{slug}/records/{entity}",
        params={"filters": json.dumps(list(filters)), **params},
    )
    assert response.status_code == 200, response.text
    return [row["id"] for row in response.json()["rows"]]


async def _second_deal(owner: AppConnection, w: World, category: str) -> uuid.UUID:
    async with in_context(owner, org_id=w.org, user_id=w.admin):
        cur = await owner.execute(
            "insert into pipeline_stages (organization_id, pipeline_id, key, name, category,"
            " position) select organization_id, pipeline_id, %s, %s, %s, 5 from deals"
            " where id = %s returning id, pipeline_id",
            (category, category.title(), category, w.deal),
        )
        stage = await cur.fetchone()
        assert stage is not None
        cur = await owner.execute(
            "insert into deals (organization_id, name, pipeline_id, stage_id, currency,"
            " position) values (%s, %s, %s, %s, 'SEK', 'b0') returning id",
            (w.org, f"Affär {category}", stage["pipeline_id"], stage["id"]),
        )
        row = await cur.fetchone()
    assert row is not None
    found: uuid.UUID = row["id"]
    return found


async def test_filters_and_sort_in_the_org_time_zone(
    client: httpx.AsyncClient,
    db: Database,
    owner_conn: AppConnection,
    app_conn: AppConnection,
    world: World,
) -> None:
    w = world
    slug = await slug_of(owner_conn, w.org)
    won = await _second_deal(owner_conn, w, "won")
    open_without = await _second_deal(owner_conn, w, "open")
    await _manual(db, w, contact=w.anna, deal=w.deal, due=date(2026, 12, 2))
    await _manual(db, w, contact=w.cilla, deal=None, due=date(2026, 11, 30))
    # 00:30 on Wednesday 2 December in Stockholm, still Tuesday in UTC.
    with clock.freeze(datetime(2026, 12, 1, 23, 30, tzinfo=UTC)):
        await as_user(app_conn, client, w.member)
        today = {"field": "next_follow_up_date", "op": "today"}
        assert await _list(client, slug, "deal", today) == [str(w.deal)]
        overdue = {"field": "next_follow_up_date", "op": "overdue"}
        assert await _list(client, slug, "person", overdue) == [str(w.cilla)]
        week = {"field": "next_follow_up_date", "op": "next_days", "value": 7}
        assert await _list(client, slug, "person", week) == [str(w.anna)]
        # Saknas on Affärer: open deals only; the won deal needs no next step.
        missing = {"field": "next_follow_up_date", "op": "empty"}
        assert await _list(client, slug, "deal", missing) == [str(open_without)]
        assert str(won) not in await _list(client, slug, "deal", missing)
        before = {"field": "next_follow_up_date", "op": "before", "value": "2026-12-01"}
        assert await _list(client, slug, "person", before) == [str(w.cilla)]
        after = {"field": "next_follow_up_date", "op": "after", "value": "2026-12-01"}
        assert await _list(client, slug, "person", after) == [str(w.anna)]
        ordered = await _list(client, slug, "person", sort="next_follow_up_date:asc")
        assert ordered[:2] == [str(w.cilla), str(w.anna)]
        # "Försenad" belongs to deadlines only.
        refused = await client.get(
            f"/api/o/{slug}/records/person",
            params={"filters": json.dumps([{"field": "created_at", "op": "overdue"}])},
        )
        assert refused.status_code == 400
        meta = await client.get(f"/api/o/{slug}/meta/person")
        assert meta.status_code == 200, meta.text
        field = next(f for f in meta.json()["fields"] if f["name"] == "next_follow_up_date")
        assert field["due"] is True and field["editable"] is False


async def test_setting_the_date_on_a_record_is_a_manual_follow_up_on_its_timeline(
    client: httpx.AsyncClient,
    owner_conn: AppConnection,
    app_conn: AppConnection,
    world: World,
) -> None:
    w = world
    slug = await slug_of(owner_conn, w.org)
    with clock.freeze(MONDAY):
        await as_user(app_conn, client, w.member)
        response = await client.post(
            f"/api/o/{slug}/follow-ups",
            json={"contact_id": str(w.cilla), "due_date": "2027-01-15", "note": "Budgeten"},
        )
        assert response.status_code == 201, response.text
        person = await client.get(f"/api/o/{slug}/people/{w.cilla}")
        assert person.status_code == 200, person.text
        assert person.json()["person"]["next_follow_up_date"] == "2027-01-15"
        entries = await timeline(client, slug, "person", w.cilla)
    assert [
        (e["event"], e["due_date"], e["actor"]) for e in entries if e["event"] == "next_date_set"
    ] == [("next_date_set", "2027-01-15", str(w.member))]
    # It shows in "Följ upp idag" on that day.
    with clock.freeze(datetime(2027, 1, 15, 8, 0, tzinfo=UTC)):
        await as_user(app_conn, client, w.member)
        queue = await client.get(f"/api/o/{slug}/follow-ups/queue", params={"owner": "me"})
    assert queue.status_code == 200, queue.text
    today = next(s for s in queue.json()["sections"] if s["key"] == "today")
    assert [r["contact"]["id"] for r in today["rows"]] == [str(w.cilla)]


async def test_another_orgs_records_never_match(
    client: httpx.AsyncClient,
    db: Database,
    owner_conn: AppConnection,
    app_conn: AppConnection,
    world: World,
) -> None:
    other = await build_world(owner_conn, "Annan Förening")
    theirs = await _manual(db, other, contact=other.cilla, deal=other.deal, due=date(2026, 12, 9))
    async with system_tx(db, other.org) as conn:
        # Overdue in the other organization (a reminder cannot be set in the past).
        await conn.execute(
            "update follow_ups set due_date = '2026-11-02' where organization_id = %s and id = %s",
            (other.org, theirs["id"]),
        )
    assert (await _dates(owner_conn, other))["cilla"] == date(2026, 11, 2)
    slug = await slug_of(owner_conn, world.org)
    with clock.freeze(MONDAY):
        await as_user(app_conn, client, world.member)
        overdue = {"field": "next_follow_up_date", "op": "overdue"}
        assert await _list(client, slug, "person", overdue) == []
        assert await _list(client, slug, "deal", overdue) == []
        # Setting a date on the other organization's contact: 404, nothing changes.
        response = await client.post(
            f"/api/o/{slug}/follow-ups",
            json={"contact_id": str(other.anna), "due_date": "2026-12-10"},
        )
        assert response.status_code == 404
        # And handing it to a member of the other organization is refused.
        response = await client.post(
            f"/api/o/{slug}/follow-ups",
            json={
                "contact_id": str(world.cilla),
                "due_date": "2026-12-10",
                "owner_user_id": str(other.member),
            },
        )
        assert response.status_code in (404, 422), response.text
    assert (await _dates(owner_conn, other))["anna"] is None
    assert (await _dates(owner_conn, world))["cilla"] is None
