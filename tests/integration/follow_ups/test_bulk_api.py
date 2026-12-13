"""Bulk actions of the "Följ upp idag" queue (#90) over the API: one request for many
rows, stale rows skipped and reported, one undo for exactly the applied rows, one batch
id in the history, one audit entry, one reassigned event, and isolation between
organizations."""

import uuid
from datetime import UTC, date, datetime
from typing import Any

import httpx
import pytest

from crm.core import clock
from crm.follow_ups import events
from integration.conftest import AppConnection
from integration.follow_ups.test_engine import World, build_world
from integration.follow_ups.test_outreach_log_api import as_user, slug_of
from integration.follow_ups.test_queue_api import add_follow_up, add_person
from integration.tenancy import add_member, create_user, in_context

pytestmark = pytest.mark.integration

# Thursday 3 December 2026, 09:00 in Stockholm.
THURSDAY = datetime(2026, 12, 3, 8, 0, tzinfo=UTC)
TUESDAY = date(2026, 12, 1)


@pytest.fixture
async def world(owner_conn: AppConnection) -> World:
    return await build_world(owner_conn)


class Bulk:
    def __init__(self, client: httpx.AsyncClient, slug: str) -> None:
        self.client = client
        self.base = f"/api/o/{slug}"

    async def post(self, action: str, rows: list[dict[str, Any]], **params: Any) -> httpx.Response:
        with clock.freeze(THURSDAY):
            return await self.client.post(
                f"{self.base}/follow-ups/bulk",
                json={
                    "action": action,
                    "items": [
                        {"id": str(r["id"]), "expected_updated_at": r["updated_at"].isoformat()}
                        for r in rows
                    ],
                    "params": params,
                },
            )

    async def undo(self, token: str) -> httpx.Response:
        with clock.freeze(THURSDAY):
            return await self.client.post(f"{self.base}/follow-ups/undo/{token}")


@pytest.fixture
async def api(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, world: World
) -> Bulk:
    with clock.freeze(THURSDAY):
        await as_user(app_conn, client, world.member)
    return Bulk(client, await slug_of(owner_conn, world.org))


async def rows(owner: AppConnection, org: uuid.UUID, ids: list[uuid.UUID]) -> list[dict]:
    async with in_context(owner, org_id=org):
        cur = await owner.execute(
            "select * from follow_ups where organization_id = %s and id = any(%s)"
            " order by array_position(%s, id)",
            (org, ids, ids),
        )
        return list(await cur.fetchall())


async def many(
    owner: AppConnection, w: World, n: int, *, kind: str = "manual", due: date = TUESDAY
) -> list[uuid.UUID]:
    """`n` contacts, each with one open follow-up of the member's."""
    created = []
    for i in range(n):
        person = await add_person(owner, w.org, "Kontakt", f"Nummer {i:03d}")
        created.append(
            await add_follow_up(
                owner,
                w.org,
                contact=person,
                owner_user=w.member,
                due=due,
                kind=kind,
                attempt=1 if kind == "no_reply" else None,
            )
        )
    return created


async def history(owner: AppConnection, org: uuid.UUID, field: str) -> list[dict]:
    async with in_context(owner, org_id=org):
        cur = await owner.execute(
            "select entity_id, old_value, new_value, request_id from record_events"
            " where organization_id = %s and entity_type = 'follow_up' and field = %s"
            " and action = 'updated' order by occurred_at, id",
            (org, field),
        )
        return list(await cur.fetchall())


async def audit(owner: AppConnection, org: uuid.UUID, action: str) -> list[dict]:
    async with in_context(owner, org_id=org):
        cur = await owner.execute(
            "select metadata, request_id from audit_log where organization_id = %s and action = %s",
            (org, action),
        )
        return list(await cur.fetchall())


# --- snooze -------------------------------------------------------------------------------


async def test_snoozing_50_rows_moves_all_of_them_in_one_batch(
    api: Bulk, owner_conn: AppConnection, world: World
) -> None:
    ids = await many(owner_conn, world, 50)
    response = await api.post("snooze", await rows(owner_conn, world.org, ids), preset="tomorrow")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["applied"] == [str(i) for i in ids] and body["skipped"] == []
    assert body["undo_token"] and body["undo_seconds"] == 10
    after = await rows(owner_conn, world.org, ids)
    # "Imorgon" from Thursday: Friday 4 December.
    assert {r["due_date"] for r in after} == {date(2026, 12, 4)}
    assert {r["snooze_count"] for r in after} == {1}
    changes = await history(owner_conn, world.org, "due_date")
    assert {c["entity_id"] for c in changes} == set(ids)
    assert {c["request_id"] for c in changes} == {body["batch_id"]}
    (entry,) = await audit(owner_conn, world.org, "follow_up.bulk_snooze")
    assert entry["request_id"] == body["batch_id"]
    assert entry["metadata"]["batch_id"] == body["batch_id"]
    assert (entry["metadata"]["requested"], entry["metadata"]["applied"]) == (50, 50)
    assert entry["metadata"]["params"]["preset"] == "tomorrow"


async def test_a_preset_counts_from_each_upcoming_rows_own_due_date(
    api: Bulk, owner_conn: AppConnection, world: World
) -> None:
    """#349: overdue rows count from today, upcoming ones from their due date."""
    overdue = await many(owner_conn, world, 2)
    upcoming = await many(owner_conn, world, 2, due=date(2026, 12, 17))
    ids = overdue + upcoming
    response = await api.post("snooze", await rows(owner_conn, world.org, ids), preset="next_week")

    assert response.status_code == 200, response.text
    assert len(response.json()["applied"]) == 4
    after = {r["id"]: r["due_date"] for r in await rows(owner_conn, world.org, ids)}
    assert {after[i] for i in overdue} == {date(2026, 12, 7)}
    assert {after[i] for i in upcoming} == {date(2026, 12, 21)}


async def test_an_unknown_preset_is_refused_before_any_row_changes(
    api: Bulk, owner_conn: AppConnection, world: World
) -> None:
    ids = await many(owner_conn, world, 2)
    response = await api.post("snooze", await rows(owner_conn, world.org, ids), preset="later")
    assert response.status_code == 422, response.text
    assert {r["due_date"] for r in await rows(owner_conn, world.org, ids)} == {TUESDAY}


async def test_rows_changed_by_someone_else_are_skipped_and_undo_reverts_only_the_rest(
    api: Bulk, owner_conn: AppConnection, world: World
) -> None:
    ids = await many(owner_conn, world, 50)
    loaded = await rows(owner_conn, world.org, ids)
    stale = ids[10:13]
    # Another member moved three of them after the page loaded.
    async with in_context(owner_conn, org_id=world.org, user_id=world.other_member):
        await owner_conn.execute(
            "update follow_ups set due_date = '2026-12-10' where id = any(%s)", (stale,)
        )

    response = await api.post("snooze", loaded, date="2026-12-08")

    assert response.status_code == 200, response.text
    body = response.json()
    assert len(body["applied"]) == 47
    assert body["skipped"] == [{"id": str(i), "reason": "stale_write"} for i in stale]
    after = {r["id"]: r["due_date"] for r in await rows(owner_conn, world.org, ids)}
    assert {after[i] for i in ids if i not in stale} == {date(2026, 12, 8)}
    assert {after[i] for i in stale} == {date(2026, 12, 10)}
    (entry,) = await audit(owner_conn, world.org, "follow_up.bulk_snooze")
    assert entry["metadata"]["skipped"] == 3
    assert entry["metadata"]["skipped_reasons"] == {"stale_write": 3}

    undone = await api.undo(body["undo_token"])
    assert undone.status_code == 200, undone.text
    assert {r["id"] for r in undone.json()["follow_ups"]} == set(body["applied"])
    reverted = {r["id"]: r for r in await rows(owner_conn, world.org, ids)}
    assert {reverted[i]["due_date"] for i in ids if i not in stale} == {TUESDAY}
    assert {reverted[i]["snooze_count"] for i in ids if i not in stale} == {0}
    # The other member's change stays.
    assert {reverted[i]["due_date"] for i in stale} == {date(2026, 12, 10)}
    assert (await api.undo(body["undo_token"])).status_code == 404


async def test_a_day_off_must_be_confirmed_for_the_whole_batch(
    api: Bulk, owner_conn: AppConnection, world: World
) -> None:
    ids = await many(owner_conn, world, 3)
    loaded = await rows(owner_conn, world.org, ids)
    asks = await api.post("snooze", loaded, date="2026-12-24")
    assert asks.status_code == 409 and asks.json()["error"]["code"] == "non_working_day"
    assert {r["due_date"] for r in await rows(owner_conn, world.org, ids)} == {TUESDAY}
    confirmed = await api.post("snooze", loaded, date="2026-12-24", confirm_non_working=True)
    assert confirmed.status_code == 200 and len(confirmed.json()["applied"]) == 3


# --- complete -----------------------------------------------------------------------------


async def test_complete_closes_manual_rows_schedules_automatic_ones_and_skips_reviews(
    api: Bulk, owner_conn: AppConnection, world: World
) -> None:
    manual = await many(owner_conn, world, 2)
    automatic = await many(owner_conn, world, 2, kind="no_reply")
    review = await add_follow_up(
        owner_conn,
        world.org,
        contact=world.cilla,
        owner_user=world.member,
        due=TUESDAY,
        kind="final_review",
        attempt=4,
    )
    ids = [*manual, *automatic, review]

    response = await api.post(
        "complete", await rows(owner_conn, world.org, ids), channel="phone", schedule_next=True
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["applied"] == [str(i) for i in [*manual, *automatic]]
    assert body["skipped"] == [{"id": str(review), "reason": "invalid_action"}]
    after = {r["id"]: r for r in await rows(owner_conn, world.org, ids)}
    assert {(after[i]["status"], after[i]["resolution"]) for i in manual} == {
        ("done", "manual_done")
    }
    # The member reached out by phone: the attempt counts and the next one is scheduled.
    assert {(after[i]["status"], after[i]["resolution"]) for i in automatic} == {("done", "sent")}
    async with in_context(owner_conn, org_id=world.org):
        cur = await owner_conn.execute(
            "select count(*) as n from follow_ups where organization_id = %s and status = 'open'"
            " and kind = 'no_reply' and attempt_number = 2",
            (world.org,),
        )
        row = await cur.fetchone()
    assert row is not None and row["n"] == 2
    assert after[review]["status"] == "open"

    undone = await api.undo(body["undo_token"])
    assert undone.status_code == 200, undone.text
    reverted = {r["id"]: r for r in await rows(owner_conn, world.org, ids)}
    assert {reverted[i]["status"] for i in ids} == {"open"}


async def test_complete_with_a_next_follow_up_needs_a_channel(
    api: Bulk, owner_conn: AppConnection, world: World
) -> None:
    ids = await many(owner_conn, world, 1)
    response = await api.post("complete", await rows(owner_conn, world.org, ids))
    assert response.status_code == 422
    assert response.json()["error"]["field"] == "channel"


# --- reassign -----------------------------------------------------------------------------


async def test_reassign_emits_one_batch_event_and_rejects_an_inactive_owner(
    api: Bulk, owner_conn: AppConnection, world: World
) -> None:
    ids = await many(owner_conn, world, 5)
    loaded = await rows(owner_conn, world.org, ids)
    inactive = await create_user(owner_conn)
    await add_member(owner_conn, world.org, inactive, "member", status="deactivated")
    reader = await create_user(owner_conn)
    await add_member(owner_conn, world.org, reader, "read_only")
    stranger = await create_user(owner_conn)

    for refused_owner in (inactive, reader, stranger):
        refused = await api.post("reassign", loaded, owner_user_id=str(refused_owner))
        assert refused.status_code == 422, refused.text
        assert refused.json()["error"]["code"] == "invalid_field"
    assert {r["owner_user_id"] for r in await rows(owner_conn, world.org, ids)} == {world.member}
    assert await history(owner_conn, world.org, "owner_user_id") == []

    batches: list[events.BatchReassigned] = []
    singles: list[events.Reassigned] = []

    async def on_batch(_conn: Any, event: events.BatchReassigned) -> None:
        batches.append(event)

    async def on_single(_conn: Any, event: events.Reassigned) -> None:
        singles.append(event)

    events.on_batch_reassigned(on_batch)
    events.on_reassigned(on_single)
    try:
        response = await api.post("reassign", loaded, owner_user_id=str(world.other_member))
    finally:
        events.remove_hook(on_batch)
        events.remove_hook(on_single)

    assert response.status_code == 200, response.text
    body = response.json()
    assert len(body["applied"]) == 5
    assert {r["owner_user_id"] for r in await rows(owner_conn, world.org, ids)} == {
        world.other_member
    }
    assert singles == []
    (batch,) = batches
    assert (batch.to_user_id, batch.by_user_id, batch.batch_id) == (
        world.other_member,
        world.member,
        body["batch_id"],
    )
    assert [e.follow_up_id for e in batch.items] == ids
    assert {e.from_user_id for e in batch.items} == {world.member}
    (entry,) = await audit(owner_conn, world.org, "follow_up.bulk_reassign")
    assert entry["metadata"]["params"]["owner_user_id"] == str(world.other_member)


# --- the request itself -------------------------------------------------------------------


async def test_malformed_batches_are_refused(
    api: Bulk, owner_conn: AppConnection, world: World
) -> None:
    ids = await many(owner_conn, world, 1)
    (row,) = await rows(owner_conn, world.org, ids)
    item = {"id": str(row["id"]), "expected_updated_at": row["updated_at"].isoformat()}
    url = f"{api.base}/follow-ups/bulk"
    with clock.freeze(THURSDAY):
        duplicate = await api.client.post(
            url, json={"action": "snooze", "items": [item, item], "params": {"preset": "tomorrow"}}
        )
        too_many = await api.client.post(
            url, json={"action": "snooze", "items": [item] * 201, "params": {"preset": "tomorrow"}}
        )
        empty = await api.client.post(
            url, json={"action": "snooze", "items": [], "params": {"preset": "tomorrow"}}
        )
        skip = await api.client.post(url, json={"action": "skip", "items": [item], "params": {}})
        both = await api.client.post(
            url,
            json={
                "action": "snooze",
                "items": [item],
                "params": {"preset": "tomorrow", "date": "2026-12-10"},
            },
        )
        unknown = await api.client.post(
            url, json={"action": "snooze", "items": [item], "params": {"preset": "someday"}}
        )
    for refused in (duplicate, too_many, empty, skip, both, unknown):
        assert refused.status_code == 422, refused.text
    (unchanged,) = await rows(owner_conn, world.org, ids)
    assert unchanged["due_date"] == TUESDAY


async def test_a_read_only_member_cannot_act_in_bulk(
    api: Bulk,
    client: httpx.AsyncClient,
    owner_conn: AppConnection,
    app_conn: AppConnection,
    world: World,
) -> None:
    ids = await many(owner_conn, world, 2)
    reader = await create_user(owner_conn)
    await add_member(owner_conn, world.org, reader, "read_only")
    with clock.freeze(THURSDAY):
        await as_user(app_conn, client, reader)
    response = await api.post("snooze", await rows(owner_conn, world.org, ids), preset="tomorrow")
    assert response.status_code == 403
    assert {r["due_date"] for r in await rows(owner_conn, world.org, ids)} == {TUESDAY}


# --- isolation ----------------------------------------------------------------------------


async def test_another_organizations_follow_up_is_skipped_and_untouched(
    api: Bulk, owner_conn: AppConnection, world: World
) -> None:
    other = await build_world(owner_conn, "Annan Förening")
    theirs = await add_follow_up(
        owner_conn, other.org, contact=other.anna, owner_user=other.member, due=TUESDAY
    )
    (their_row,) = await rows(owner_conn, other.org, [theirs])
    mine = await many(owner_conn, world, 1)
    (my_row,) = await rows(owner_conn, world.org, mine)

    response = await api.post("snooze", [my_row, their_row], preset="tomorrow")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["applied"] == [str(mine[0])]
    assert body["skipped"] == [{"id": str(theirs), "reason": "not_found"}]
    (after,) = await rows(owner_conn, other.org, [theirs])
    assert after == their_row
    assert await history(owner_conn, other.org, "due_date") == []

    # Nor can a batch hand A's rows to one of B's members.
    (my_row,) = await rows(owner_conn, world.org, mine)
    refused = await api.post("reassign", [my_row], owner_user_id=str(other.member))
    assert refused.status_code == 422 and refused.json()["error"]["code"] == "invalid_field"
