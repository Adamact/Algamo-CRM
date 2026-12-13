"""The notifications API (#96): the caller's own notifications in the organization of the
URL, names read when shown, read state, preferences (audit log and field history), badges
that match the queue and Uppgifter, and the link rule."""

import uuid
from datetime import date
from typing import Any

import httpx
import pytest
from psycopg.errors import CheckViolation

from crm.core import clock
from crm.notifications.types import InvalidLinkPath, check_link_path
from integration.conftest import AppConnection
from integration.follow_ups.test_engine import World, build_world
from integration.follow_ups.test_outreach_log_api import as_user, slug_of
from integration.follow_ups.test_queue_api import THURSDAY, Queue, section
from integration.tenancy import add_member, in_context

pytestmark = pytest.mark.integration


@pytest.fixture
async def world(owner_conn: AppConnection) -> World:
    return await build_world(owner_conn, "Notiser API AB")


@pytest.fixture
async def api(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, world: World
) -> Queue:
    # Signed in at the real time: most tests call the API unfrozen, and a session last seen
    # on THURSDAY is idle (7 days) from 10 December on. Frozen requests come before
    # last_seen_at, so they pass too.
    await as_user(app_conn, client, world.member)
    return Queue(client, await slug_of(owner_conn, world.org))


async def insert(
    owner: AppConnection,
    org: uuid.UUID,
    recipient: uuid.UUID,
    type_: str = "daily_summary",
    *,
    params: str = '{"due": 1, "overdue": 0, "tasks": 0}',
    link: str = "/follow-ups",
    entity: tuple[str, uuid.UUID] | None = None,
    actor: uuid.UUID | None = None,
) -> uuid.UUID:
    async with in_context(owner, org_id=org):
        cur = await owner.execute(
            "insert into notifications (organization_id, recipient_user_id, type, params,"
            " link_path, entity_type, entity_id, actor_user_id, created_at)"
            " values (%s, %s, %s, %s::jsonb, %s, %s, %s, %s, clock_timestamp()) returning id",
            (
                org,
                recipient,
                type_,
                params,
                link,
                entity[0] if entity else None,
                entity[1] if entity else None,
                actor,
            ),
        )
        row = await cur.fetchone()
    assert row is not None
    found: uuid.UUID = row["id"]
    return found


async def get(api: Queue, path: str, **params: str) -> dict[str, Any]:
    response = await api.client.get(f"{api.base}{path}", params=params)
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


async def test_the_list_is_the_callers_own_newest_first_in_pages(
    api: Queue, owner_conn: AppConnection, world: World
) -> None:
    ids = [await insert(owner_conn, world.org, world.member) for _ in range(23)]
    await insert(owner_conn, world.org, world.other_member)  # someone else's

    first = await get(api, "/notifications")
    assert [n["id"] for n in first["notifications"]] == [str(i) for i in reversed(ids[3:])]
    second = await get(api, "/notifications", cursor=first["next_cursor"])
    assert [n["id"] for n in second["notifications"]] == [str(i) for i in reversed(ids[:3])]
    assert second["next_cursor"] is None
    bad = await api.client.get(f"{api.base}/notifications", params={"cursor": "nonsense"})
    assert bad.status_code == 400

    summary = await get(api, "/notifications/summary")
    assert summary["unread"] == 23


async def test_names_are_read_when_shown_and_a_deleted_record_is_reported(
    api: Queue, owner_conn: AppConnection, world: World
) -> None:
    async with in_context(owner_conn, org_id=world.org):
        cur = await owner_conn.execute(
            "insert into tasks (organization_id, title) values (%s, 'Skicka offert') returning id",
            (world.org,),
        )
        task = (await cur.fetchone())["id"]  # type: ignore[index]
    await insert(
        owner_conn,
        world.org,
        world.member,
        "task_assigned",
        params="{}",
        link="/uppgifter",
        entity=("task", task),
        actor=world.admin,
    )
    await insert(
        owner_conn,
        world.org,
        world.member,
        "reply_received",
        params="{}",
        link=f"/people/{world.bo}",
        entity=("person", world.bo),
    )
    async with in_context(owner_conn, org_id=world.org):
        await owner_conn.execute("update tasks set title = 'Skicka avtal' where id = %s", (task,))
    shown = (await get(api, "/notifications"))["notifications"]
    reply, assigned = shown
    assert (assigned["entity_name"], assigned["entity_deleted"]) == ("Skicka avtal", False)
    assert assigned["actor_name"] is not None and assigned["params"] == {}
    assert reply["entity_type"] == "person" and reply["entity_name"]
    assert reply["link_path"] == f"/people/{world.bo}"

    async with in_context(owner_conn, org_id=world.org):
        await owner_conn.execute("update tasks set deleted_at = now() where id = %s", (task,))
    assigned = (await get(api, "/notifications"))["notifications"][1]
    assert (assigned["entity_name"], assigned["entity_deleted"]) == (None, True)

    # A contact merged into another (#62) keeps its name and its link: the record page
    # redirects to the survivor.
    async with in_context(owner_conn, org_id=world.org):
        await owner_conn.execute(
            "update people set deleted_at = now(), merged_into_id = %s where id = %s",
            (world.anna, world.bo),
        )
    reply = (await get(api, "/notifications"))["notifications"][0]
    assert reply["entity_name"] and reply["entity_deleted"] is False


async def test_marking_read_is_the_callers_own_and_audited(
    api: Queue, owner_conn: AppConnection, world: World
) -> None:
    mine = [await insert(owner_conn, world.org, world.member) for _ in range(3)]
    theirs = await insert(owner_conn, world.org, world.other_member)

    one = await api.client.post(f"{api.base}/notifications/{mine[0]}/read")
    assert one.status_code == 200 and one.json()["read_at"] is not None
    again = await api.client.post(f"{api.base}/notifications/{mine[0]}/read")
    assert again.json()["read_at"] == one.json()["read_at"]
    other = await api.client.post(f"{api.base}/notifications/{theirs}/read")
    assert other.status_code == 404
    assert (await get(api, "/notifications/summary"))["unread"] == 2

    everything = await api.client.post(f"{api.base}/notifications/read-all")
    assert everything.json() == {"updated": 2}
    assert (await get(api, "/notifications/summary"))["unread"] == 0

    async with in_context(owner_conn, org_id=world.org):
        cur = await owner_conn.execute("select read_at from notifications where id = %s", (theirs,))
        assert (await cur.fetchone())["read_at"] is None  # type: ignore[index]
        cur = await owner_conn.execute(
            "select route from audit_log where organization_id = %s and actor_user_id = %s"
            " and action = 'http.request' and route like %s order by occurred_at",
            (world.org, world.member, "%/notifications/%"),
        )
        routes = [row["route"] for row in await cur.fetchall()]
    assert routes.count("/api/o/{org_slug}/notifications/{notification_id}/read") == 3
    assert routes.count("/api/o/{org_slug}/notifications/read-all") == 1


async def test_preferences_are_per_type_audited_and_in_the_history(
    api: Queue, owner_conn: AppConnection, world: World
) -> None:
    initial = await get(api, "/notifications/preferences")
    assert [p["type"] for p in initial["preferences"]] == [
        "task_assigned",
        "task_due",
        "reply_received",
        "follow_ups_reassigned",
        "final_review_due",
        "daily_summary",
        "webhook_disabled",
        "newsletter_complaint",
    ]
    assert all(p["enabled"] for p in initial["preferences"])

    url = f"{api.base}/notifications/preferences"
    off = await api.client.put(
        url, json={"preferences": [{"type": "daily_summary", "enabled": False}]}
    )
    assert off.status_code == 200, off.text
    assert {p["type"]: p["enabled"] for p in off.json()["preferences"]}["daily_summary"] is False
    # Turning a type on that was never off stores nothing; on again is a change.
    await api.client.put(url, json={"preferences": [{"type": "task_due", "enabled": True}]})
    await api.client.put(url, json={"preferences": [{"type": "daily_summary", "enabled": True}]})
    bad = await api.client.put(url, json={"preferences": [{"type": "sms", "enabled": True}]})
    assert bad.status_code == 422

    async with in_context(owner_conn, org_id=world.org):
        cur = await owner_conn.execute(
            "select type, enabled from notification_preferences where organization_id = %s"
            " and user_id = %s",
            (world.org, world.member),
        )
        assert [dict(r) for r in await cur.fetchall()] == [
            {"type": "daily_summary", "enabled": True}
        ]
        cur = await owner_conn.execute(
            "select e.action, e.field, e.old_value, e.new_value, e.actor_user_id"
            " from record_events e where e.organization_id = %s"
            " and e.entity_type = 'notification_preference' order by e.occurred_at, e.id",
            (world.org,),
        )
        history = [dict(r) for r in await cur.fetchall()]
        cur = await owner_conn.execute(
            "select count(*) as n from audit_log where organization_id = %s"
            " and actor_user_id = %s and route = '/api/o/{org_slug}/notifications/preferences'",
            (world.org, world.member),
        )
        audited = (await cur.fetchone())["n"]  # type: ignore[index]
    assert [(h["action"], h["field"]) for h in history] == [
        ("created", None),
        ("updated", "enabled"),
    ]
    assert (history[1]["old_value"], history[1]["new_value"]) == (False, True)
    assert {h["actor_user_id"] for h in history} == {world.member}
    assert audited == 4  # every PUT, the refused one included (#19)


async def test_badges_match_the_queue_and_uppgifter(
    api: Queue, owner_conn: AppConnection, world: World
) -> None:
    async with in_context(owner_conn, org_id=world.org):
        for contact, due, owner in (
            (world.anna, date(2026, 12, 1), world.member),
            (world.bo, date(2026, 12, 3), world.member),
            (world.cilla, date(2026, 12, 7), world.member),  # upcoming: not in the badge
            (world.cilla, date(2026, 12, 1), world.other_member),  # someone else's
        ):
            await owner_conn.execute(
                "insert into follow_ups (organization_id, contact_id, owner_user_id, kind,"
                " due_date, original_due_date) values (%s, %s, %s, 'manual', %s, %s)",
                (world.org, contact, owner, due, due),
            )
        for due, assignee in (
            (date(2026, 12, 2), world.member),
            (date(2026, 12, 3), world.member),
            (date(2026, 12, 4), world.member),
            (None, world.member),
            (date(2026, 12, 3), world.other_member),
        ):
            await owner_conn.execute(
                "insert into tasks (organization_id, title, due_date, assignee_user_id)"
                " values (%s, 'Ring', %s, %s)",
                (world.org, due, assignee),
            )
    with clock.freeze(THURSDAY):
        badges = (await get(api, "/notifications/summary"))["badges"]
        queue = await api.get()
        tasks = (await get(api, "/tasks", assignee="me", status="open"))["tasks"]
    assert (
        badges["follow_ups"]
        == section(queue, "overdue")["count"] + section(queue, "today")["count"]
    )
    assert badges["follow_ups"] == 2
    assert badges["tasks"] == sum(t["bucket"] in ("overdue", "today") for t in tasks) == 2


async def test_a_member_of_two_organizations_sees_each_ones_only_there(
    api: Queue, owner_conn: AppConnection, client: httpx.AsyncClient, world: World
) -> None:
    other = await build_world(owner_conn, "Andra Notiser AB")
    await add_member(owner_conn, other.org, world.member, "member")
    here = await insert(owner_conn, world.org, world.member)
    there = await insert(owner_conn, other.org, world.member)

    other_base = f"/api/o/{await slug_of(owner_conn, other.org)}"
    listed_here = await get(api, "/notifications")
    listed_there = (await client.get(f"{other_base}/notifications")).json()
    assert [n["id"] for n in listed_here["notifications"]] == [str(here)]
    assert [n["id"] for n in listed_there["notifications"]] == [str(there)]
    assert (await client.get(f"{other_base}/notifications/summary")).json()["unread"] == 1
    # This organization's id under the other organization's URL is not found.
    wrong = await client.post(f"{other_base}/notifications/{here}/read")
    assert wrong.status_code == 404


@pytest.mark.parametrize(
    "path",
    ["//evil.example", "https://evil.example", "/\\evil.example", "/ x", "follow-ups", ""],
)
async def test_link_paths_outside_the_app_are_refused(
    owner_conn: AppConnection, world: World, path: str
) -> None:
    with pytest.raises(InvalidLinkPath):
        check_link_path(path)
    with pytest.raises(CheckViolation):
        await insert(owner_conn, world.org, world.member, link=path)
