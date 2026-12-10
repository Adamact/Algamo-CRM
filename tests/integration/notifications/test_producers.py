"""Event-driven notifications (#96): a task assigned by someone else, follow-ups handed
over (one at a time, in bulk, by a handover) and a reply, each made once, in the same
transaction, never for the actor and never for a member who turned the type off."""

import uuid
from datetime import timedelta
from typing import Any

import pytest

from crm.core import clock
from crm.core.db import Database
from integration.conftest import AppConnection
from integration.follow_ups.test_engine import MONDAY, World, db, replied, sent  # noqa: F401
from integration.follow_ups.test_queue_api import THURSDAY, Queue, queue, world  # noqa: F401
from integration.tenancy import in_context

pytestmark = pytest.mark.integration


async def notifications_of(
    owner: AppConnection, org: uuid.UUID, user: uuid.UUID
) -> list[dict[str, Any]]:
    async with in_context(owner, org_id=org):
        cur = await owner.execute(
            "select type, params, link_path, entity_type, entity_id, actor_user_id, dedupe_key"
            " from notifications where organization_id = %s and recipient_user_id = %s"
            " order by created_at, id",
            (org, user),
        )
        return [dict(row) for row in await cur.fetchall()]


async def new_task(queue: Queue, world: World, assignee: uuid.UUID) -> str:  # noqa: F811
    response = await queue.client.post(
        f"{queue.base}/tasks",
        json={
            "title": "Skicka offert",
            "due_date": "2026-12-04",
            "assignee_user_id": str(assignee),
            "links": [{"entity_type": "person", "id": str(world.cilla)}],
        },
    )
    assert response.status_code == 201, response.text
    task_id: str = response.json()["task"]["id"]
    return task_id


async def follow_up_rows(owner: AppConnection, org: uuid.UUID) -> list[dict[str, Any]]:
    async with in_context(owner, org_id=org):
        cur = await owner.execute(
            "select id, updated_at, contact_id from follow_ups where organization_id = %s"
            " and status = 'open' and kind = 'no_reply' order by contact_id",
            (org,),
        )
        return [dict(row) for row in await cur.fetchall()]


async def test_assigning_a_task_to_another_member_notifies_only_them(
    queue: Queue,  # noqa: F811
    owner_conn: AppConnection,
    world: World,  # noqa: F811
) -> None:
    task = await new_task(queue, world, world.other_member)
    await new_task(queue, world, world.member)  # my own: nobody is told

    theirs = await notifications_of(owner_conn, world.org, world.other_member)
    assert [(n["type"], n["entity_type"], str(n["entity_id"])) for n in theirs] == [
        ("task_assigned", "task", task)
    ]
    assert theirs[0]["actor_user_id"] == world.member
    assert theirs[0]["link_path"] == "/uppgifter" and theirs[0]["params"] == {}
    assert await notifications_of(owner_conn, world.org, world.member) == []


async def test_a_member_who_turned_the_type_off_gets_none(
    queue: Queue,  # noqa: F811
    owner_conn: AppConnection,
    world: World,  # noqa: F811
) -> None:
    async with in_context(owner_conn, org_id=world.org):
        await owner_conn.execute(
            "insert into notification_preferences (organization_id, user_id, type, enabled)"
            " values (%s, %s, 'task_assigned', false)",
            (world.org, world.other_member),
        )
    await new_task(queue, world, world.other_member)
    assert await notifications_of(owner_conn, world.org, world.other_member) == []


async def test_follow_ups_handed_over_make_one_notification_per_batch(
    queue: Queue,  # noqa: F811
    owner_conn: AppConnection,
    db: Database,  # noqa: F811
    world: World,  # noqa: F811
) -> None:
    for contact in (world.anna, world.bo, world.cilla):
        await sent(db, world, contact, MONDAY)
    one, *rest = await follow_up_rows(owner_conn, world.org)

    with clock.freeze(THURSDAY):
        single = await queue.client.post(
            f"{queue.base}/follow-ups/{one['id']}/reassign",
            json={"owner_user_id": str(world.other_member)},
        )
        assert single.status_code == 200, single.text
        bulk = await queue.client.post(
            f"{queue.base}/follow-ups/bulk",
            json={
                "action": "reassign",
                "items": [
                    {"id": str(r["id"]), "expected_updated_at": r["updated_at"].isoformat()}
                    for r in rest
                ],
                "params": {"owner_user_id": str(world.other_member)},
            },
        )
        assert bulk.status_code == 200, bulk.text

    theirs = await notifications_of(owner_conn, world.org, world.other_member)
    assert [(n["type"], n["params"]) for n in theirs] == [
        ("follow_ups_reassigned", {"count": 1}),
        ("follow_ups_reassigned", {"count": 2}),
    ]
    assert {n["actor_user_id"] for n in theirs} == {world.member}
    assert {n["link_path"] for n in theirs} == {"/follow-ups"}
    assert await notifications_of(owner_conn, world.org, world.member) == []


async def test_a_handover_notifies_the_receiver_once_with_the_counts(
    queue: Queue,  # noqa: F811
    owner_conn: AppConnection,
    db: Database,  # noqa: F811
    world: World,  # noqa: F811
) -> None:
    await sent(db, world, world.cilla, MONDAY)
    (row,) = await follow_up_rows(owner_conn, world.org)
    task = await new_task(queue, world, world.member)

    moved = await queue.client.post(
        f"{queue.base}/handover",
        json={
            "from_user_id": str(world.member),
            "to_user_id": str(world.other_member),
            "records": {"follow_up": [str(row["id"])], "task": [task]},
        },
    )
    assert moved.status_code == 200, moved.text

    theirs = await notifications_of(owner_conn, world.org, world.other_member)
    assert [(n["type"], n["params"], n["actor_user_id"]) for n in theirs] == [
        ("follow_ups_reassigned", {"count": 1, "records": 2}, world.member)
    ]


async def test_a_reply_notifies_the_owner_once_even_when_it_closes_several_follow_ups(
    owner_conn: AppConnection,
    db: Database,  # noqa: F811
    world: World,  # noqa: F811
) -> None:
    # Anna and Bo work at the same company: with the default company scope, Bo's reply
    # closes both of the member's follow-ups.
    await sent(db, world, world.anna, MONDAY)
    await sent(db, world, world.bo, MONDAY)
    # Found by mail sync: no actor.
    await replied(db, world, world.bo, MONDAY + timedelta(days=1), actor=None)

    mine = await notifications_of(owner_conn, world.org, world.member)
    assert [(n["type"], n["entity_type"], n["entity_id"]) for n in mine] == [
        ("reply_received", "person", world.bo)
    ]
    assert mine[0]["link_path"] == f"/people/{world.bo}"
    assert mine[0]["actor_user_id"] is None and mine[0]["dedupe_key"].startswith("reply:")
    assert await notifications_of(owner_conn, world.org, world.other_member) == []


async def test_a_reply_is_not_notified_to_the_member_who_recorded_it(
    owner_conn: AppConnection,
    db: Database,  # noqa: F811
    world: World,  # noqa: F811
) -> None:
    # The owner marks their own follow-up replied: nothing to tell them.
    await sent(db, world, world.anna, MONDAY)
    await replied(db, world, world.anna, MONDAY + timedelta(days=1))
    assert await notifications_of(owner_conn, world.org, world.member) == []

    # An admin records the reply on the member's follow-up: the member hears of it.
    await sent(db, world, world.cilla, MONDAY)
    await replied(db, world, world.cilla, MONDAY + timedelta(days=1), actor=world.admin)
    mine = await notifications_of(owner_conn, world.org, world.member)
    assert [(n["type"], n["entity_id"], n["actor_user_id"]) for n in mine] == [
        ("reply_received", world.cilla, world.admin)
    ]
