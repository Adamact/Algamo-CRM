"""Tasks (#41)."""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import httpx
import pytest

from crm.core import clock
from crm.core.db import Database
from crm.kunder import events
from crm.kunder import tasks as service
from crm.kunder.templates import seed_kunder_defaults
from crm.tenant.tx import system_tx
from integration.conftest import AppConnection, HarnessDatabase
from integration.isolation.schema_checks import table_violations
from integration.tenancy import add_member, create_user, in_context
from integration.test_members import Org, as_user, make_org

pytestmark = pytest.mark.integration


@dataclass(frozen=True)
class World:
    a: Org
    b: Org


@pytest.fixture
async def world(owner_conn: AppConnection, test_database: HarnessDatabase) -> AsyncIterator[World]:
    a = await make_org(owner_conn, "Uppgifter A AB")
    b = await make_org(owner_conn, "Uppgifter B AB")
    db = Database(test_database.app_url, max_size=1)
    await db.open()
    try:
        for org in (a, b):
            async with system_tx(db, org.id) as conn:
                await seed_kunder_defaults(conn, org.id, "sales_b2b")
    finally:
        await db.close()
    yield World(a, b)


async def post(
    client: httpx.AsyncClient, org: Org, path: str, body: dict[str, Any]
) -> dict[str, Any]:
    response = await client.post(f"/api/o/{org.slug}/{path}", json=body)
    assert response.status_code in (200, 201), response.text
    return response.json()


async def new_task(
    client: httpx.AsyncClient, org: Org, links: list[tuple[str, str]], **values: Any
) -> dict[str, Any]:
    body = {
        "title": "Skicka referenscase",
        **values,
        "links": [{"entity_type": e, "id": i} for e, i in links],
    }
    return (await post(client, org, "tasks", body))["task"]


async def timeline(
    client: httpx.AsyncClient, org: Org, entity: str, record: str, **params: Any
) -> list[dict[str, Any]]:
    response = await client.get(f"/api/o/{org.slug}/timeline/{entity}/{record}", params=params)
    assert response.status_code == 200, response.text
    return response.json()["items"]


async def test_tables_pass_the_isolation_schema_checks(owner_conn: AppConnection) -> None:
    for table in ("tasks", "task_links"):
        assert await table_violations(owner_conn, "public", table) == [], table


async def test_create_complete_reopen_with_history_on_every_linked_record(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, world: World
) -> None:
    org = world.a
    await as_user(app_conn, client, org.member)
    company = (await post(client, org, "companies", {"name": "Attestro Kund AB"}))["company"]
    person = (
        await post(client, org, "people", {"first_name": "Anna", "company_id": company["id"]})
    )["person"]

    task = await new_task(
        client, org, [("person", person["id"]), ("company", company["id"])], due_date="2026-12-24"
    )
    assert task["assignee_user_id"] == str(org.member) and task["status"] == "todo"
    assert len(task["links"]) == 2
    url = f"/api/o/{org.slug}/tasks/{task['id']}"

    changed = await client.patch(
        url,
        json={"changes": [{"field": "title", "expected": task["title"], "value": "Skicka case"}]},
    )
    assert changed.status_code == 200, changed.text
    done = (await client.post(f"{url}/complete")).json()["task"]
    assert done["status"] == "done" and done["completed_at"]
    again = (await client.post(f"{url}/complete")).json()["task"]
    assert again["completed_at"] == done["completed_at"]

    for entity, record in (("person", person["id"]), ("company", company["id"])):
        items = await timeline(client, org, entity, record, kinds="task")
        assert [i["payload"]["event"] for i in items] == ["completed", "created"]
        assert items[0]["payload"]["title"] == "Skicka case"

    reopened = (await client.post(f"{url}/reopen")).json()["task"]
    assert (reopened["status"], reopened["completed_at"]) == ("todo", None)
    history = await timeline(client, org, "task", task["id"], kinds="history")
    async with in_context(owner_conn, org_id=org.id):
        cur = await owner_conn.execute(
            "select distinct field from record_events where entity_id = %s and field is not null",
            (task["id"],),
        )
        fields = {r["field"] for r in await cur.fetchall()}
    assert {"title", "status", "completed_at", "completed_by_user_id"} <= fields
    assert history[-1]["payload"]["action"] == "created"


async def test_patch_merges_edits_of_different_fields_and_conflicts_on_the_same(
    client: httpx.AsyncClient, app_conn: AppConnection, world: World
) -> None:
    org = world.a
    await as_user(app_conn, client, org.member)
    company = (await post(client, org, "companies", {"name": "Konflikt AB"}))["company"]
    task = await new_task(client, org, [("company", company["id"])])
    url = f"/api/o/{org.slug}/tasks/{task['id']}"

    first = await client.patch(
        url, json={"changes": [{"field": "due_date", "expected": None, "value": "2027-01-10"}]}
    )
    second = await client.patch(
        url, json={"changes": [{"field": "description", "expected": None, "value": "Bifoga pdf"}]}
    )
    stale = await client.patch(
        url, json={"changes": [{"field": "due_date", "expected": None, "value": "2027-02-01"}]}
    )

    assert (first.status_code, second.status_code) == (200, 200)
    assert second.json()["task"]["due_date"] == "2027-01-10"
    assert stale.status_code == 409


async def test_assignee_rules_and_the_assigned_hook(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, world: World
) -> None:
    org = world.a
    calls: list[tuple[UUID | None, UUID | None, bool]] = []

    async def hook(conn: Any, ctx: Any, event: events.TaskAssigned) -> None:
        assert (event.organization_id, event.assigned_by_user_id) == (org.id, ctx.user.id)
        cur = await conn.execute("select 1 from tasks where id = %s", (event.task_id,))
        seen = await cur.fetchone() is not None
        calls.append((event.old_assignee_user_id, event.new_assignee_user_id, seen))

    events.on_task_assigned(hook)
    try:
        await as_user(app_conn, client, org.member)
        company = (await post(client, org, "companies", {"name": "Tilldelning AB"}))["company"]
        mine = await new_task(client, org, [("company", company["id"])])
        assert calls == []
        theirs = await new_task(
            client, org, [("company", company["id"])], assignee_user_id=str(org.admin)
        )
        assert calls == [(None, org.admin, True)]
        await client.patch(
            f"/api/o/{org.slug}/tasks/{mine['id']}",
            json={
                "changes": [
                    {
                        "field": "assignee_user_id",
                        "expected": str(org.member),
                        "value": str(org.admin),
                    }
                ]
            },
        )
        assert calls == [(None, org.admin, True), (org.member, org.admin, True)]

        # Taking a task yourself, or saving the same assignee again, emits nothing.
        take = await client.patch(
            f"/api/o/{org.slug}/tasks/{theirs['id']}",
            json={
                "changes": [
                    {
                        "field": "assignee_user_id",
                        "expected": str(org.admin),
                        "value": str(org.member),
                    }
                ]
            },
        )
        assert take.status_code == 200, take.text
        assert len(calls) == 2
    finally:
        events.remove_hook(hook)

    outsider = await create_user(owner_conn)
    other = await create_user(owner_conn)
    await add_member(owner_conn, world.b.id, other)
    for user in (outsider, other, org.reader):
        response = await client.post(
            f"/api/o/{org.slug}/tasks",
            json={
                "title": "x",
                "assignee_user_id": str(user),
                "links": [{"entity_type": "company", "id": company["id"]}],
            },
        )
        assert (response.status_code, response.json()["error"]["code"]) == (
            422,
            "owner_not_assignable",
        )
    async with in_context(owner_conn, org_id=org.id):
        with pytest.raises(Exception, match="tasks_assignee_user_id_fkey"):
            async with owner_conn.transaction():
                await owner_conn.execute(
                    "update tasks set assignee_user_id = %s where id = %s", (other, theirs["id"])
                )


async def test_unlink_relink_delete_restore(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, world: World
) -> None:
    org = world.a
    await as_user(app_conn, client, org.member)
    company = (await post(client, org, "companies", {"name": "Länk AB"}))["company"]
    other = (await post(client, org, "companies", {"name": "Andra AB"}))["company"]
    task = await new_task(client, org, [("company", company["id"])])
    url = f"/api/o/{org.slug}/tasks/{task['id']}"

    added = (
        await post(
            client, org, f"tasks/{task['id']}/links", {"entity_type": "company", "id": other["id"]}
        )
    )["task"]
    link = next(link for link in added["links"] if link["record_id"] == other["id"])
    assert (await client.delete(f"{url}/links/{link['id']}")).status_code == 200
    await post(
        client, org, f"tasks/{task['id']}/links", {"entity_type": "company", "id": other["id"]}
    )
    assert (await client.delete(url)).status_code == 204
    assert (await client.get(url)).status_code == 404
    assert (await client.post(f"{url}/restore")).status_code == 200

    async with in_context(owner_conn, org_id=org.id):
        cur = await owner_conn.execute(
            "select count(*) as n from task_links where task_id = %s and company_id = %s",
            (task["id"], other["id"]),
        )
        assert await cur.fetchone() == {"n": 1}
        cur = await owner_conn.execute(
            "select action from record_events where entity_id = %s order by occurred_at",
            (link["id"],),
        )
        assert [r["action"] for r in await cur.fetchall()] == ["created", "deleted", "restored"]
        cur = await owner_conn.execute(
            "select action from record_events where entity_id = %s and action <> 'updated'"
            " order by occurred_at",
            (task["id"],),
        )
        assert [r["action"] for r in await cur.fetchall()] == ["created", "deleted", "restored"]


async def test_lists_mine_all_and_inactive(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, world: World
) -> None:
    org = world.a
    leaver = await create_user(owner_conn)
    await add_member(owner_conn, org.id, leaver, role="member")
    await as_user(app_conn, client, org.member)
    company = (await post(client, org, "companies", {"name": "Lista AB"}))["company"]
    mine = await new_task(client, org, [("company", company["id"])], due_date="2020-01-01")
    left = await new_task(client, org, [("company", company["id"])], assignee_user_id=str(leaver))
    async with in_context(owner_conn, org_id=org.id):
        await owner_conn.execute(
            "update memberships set status = 'deactivated'"
            " where organization_id = %s and user_id = %s",
            (org.id, leaver),
        )

    listed = (
        await client.get(f"/api/o/{org.slug}/tasks", params={"assignee": "me", "status": "open"})
    ).json()["tasks"]
    assert [(t["id"], t["bucket"]) for t in listed] == [(mine["id"], "overdue")]
    everyone = (await client.get(f"/api/o/{org.slug}/tasks", params={"assignee": "all"})).json()[
        "tasks"
    ]
    assert {t["id"] for t in everyone} == {mine["id"], left["id"]}
    on_company = (
        await client.get(f"/api/o/{org.slug}/tasks", params={"company_id": company["id"]})
    ).json()["tasks"]
    assert len(on_company) == 2
    assert (
        await client.get(f"/api/o/{org.slug}/tasks", params={"assignee": "inactive"})
    ).status_code == 403

    await as_user(app_conn, client, org.admin)
    inactive = (
        await client.get(f"/api/o/{org.slug}/tasks", params={"assignee": "inactive"})
    ).json()["tasks"]
    assert [t["id"] for t in inactive] == [left["id"]]


async def test_completed_event_once_per_completion(
    client: httpx.AsyncClient, app_conn: AppConnection, world: World
) -> None:
    org = world.a
    completed: list[events.TaskCompleted] = []

    async def hook(conn: Any, ctx: Any, event: events.TaskCompleted) -> None:
        completed.append(event)

    events.on_task_completed(hook)
    try:
        await as_user(app_conn, client, org.member)
        company = (await post(client, org, "companies", {"name": "Klar AB"}))["company"]
        task = await new_task(client, org, [("company", company["id"])])
        url = f"/api/o/{org.slug}/tasks/{task['id']}"
        await post(client, org, f"tasks/{task['id']}/complete", {})
        await post(client, org, f"tasks/{task['id']}/complete", {})  # already done: no event
        assert [(e.task_id, e.completed_by_user_id) for e in completed] == [
            (UUID(task["id"]), org.member)
        ]
        await post(client, org, f"tasks/{task['id']}/reopen", {})
        patched = await client.patch(
            url, json={"changes": [{"field": "status", "expected": "todo", "value": "done"}]}
        )
        assert patched.status_code == 200, patched.text
        assert len(completed) == 2
        assert completed[1].assignee_user_id == org.member
    finally:
        events.remove_hook(hook)


async def test_grouping_around_midnight_in_stockholm_and_done_days(
    client: httpx.AsyncClient, app_conn: AppConnection, world: World
) -> None:
    org = world.a
    await as_user(app_conn, client, org.member)
    company = (await post(client, org, "companies", {"name": "Midnatt AB"}))["company"]
    task = await new_task(client, org, [("company", company["id"])], due_date="2026-06-15")

    async def bucket(at: datetime) -> str:
        with clock.freeze(at):
            response = await client.get(f"/api/o/{org.slug}/tasks", params={"assignee": "me"})
        [listed] = response.json()["tasks"]
        return listed["bucket"]

    # Stockholm is UTC+2 in June: the 15th ends at 22:00 UTC.
    assert await bucket(datetime(2026, 6, 14, 21, 59, tzinfo=UTC)) == "upcoming"
    assert await bucket(datetime(2026, 6, 14, 22, 0, tzinfo=UTC)) == "today"
    assert await bucket(datetime(2026, 6, 15, 21, 59, tzinfo=UTC)) == "today"
    assert await bucket(datetime(2026, 6, 15, 22, 0, tzinfo=UTC)) == "overdue"

    done_at = datetime(2026, 6, 16, 9, 0, tzinfo=UTC)
    with clock.freeze(done_at):
        await post(client, org, f"tasks/{task['id']}/complete", {})
    still_open = await new_task(client, org, [("company", company["id"])], title="Öppen")

    async def listed_ids(at: datetime, **params: Any) -> set[str]:
        with clock.freeze(at):
            response = await client.get(
                f"/api/o/{org.slug}/tasks", params={"assignee": "me", **params}
            )
        assert response.status_code == 200, response.text
        return {t["id"] for t in response.json()["tasks"]}

    day_29 = done_at + timedelta(days=29)
    day_31 = done_at + timedelta(days=31)
    assert await listed_ids(day_29, done_days=30) == {task["id"], still_open["id"]}
    assert await listed_ids(day_31, done_days=30) == {still_open["id"]}
    assert await listed_ids(day_29, done_days=30, status="done") == {task["id"]}
    assert await listed_ids(day_31, done_days=30, status="done") == set()
    assert await listed_ids(day_31) == {task["id"], still_open["id"]}
    bad = await client.get(f"/api/o/{org.slug}/tasks", params={"done_days": 0})
    assert bad.status_code == 422


async def test_handover_moves_open_tasks_only(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, world: World
) -> None:
    org = world.a
    await as_user(app_conn, client, org.member)
    company = (await post(client, org, "companies", {"name": "Överlämning AB"}))["company"]
    open_task = await new_task(client, org, [("company", company["id"])])
    done_task = await new_task(client, org, [("company", company["id"])])
    await client.post(f"/api/o/{org.slug}/tasks/{done_task['id']}/complete")

    await as_user(app_conn, client, org.admin)
    preview = (await client.get(f"/api/o/{org.slug}/handover/preview/{org.member}")).json()
    tasks = next(t for t in preview["types"] if t["entity_type"] == "task")
    assert tasks["ids"] == [open_task["id"]]
    moved = await client.post(
        f"/api/o/{org.slug}/handover",
        json={
            "from_user_id": str(org.member),
            "to_user_id": str(org.admin),
            "records": {"task": [open_task["id"], done_task["id"]]},
        },
    )
    assert moved.status_code == 200, moved.text

    got = {t["id"]: t for t in (await client.get(f"/api/o/{org.slug}/tasks")).json()["tasks"]}
    assert got[open_task["id"]]["assignee_user_id"] == str(org.admin)
    assert got[done_task["id"]]["assignee_user_id"] == str(org.member)
    async with in_context(owner_conn, org_id=org.id):
        cur = await owner_conn.execute(
            "select source from record_events where entity_id = %s and field = 'assignee_user_id'",
            (open_task["id"],),
        )
        assert [r["source"] for r in await cur.fetchall()] == ["handover"]


async def test_isolation_readers_list_open_tasks_and_audit(
    client: httpx.AsyncClient,
    owner_conn: AppConnection,
    app_conn: AppConnection,
    world: World,
    test_database: HarnessDatabase,
) -> None:
    await as_user(app_conn, client, world.a.member)
    company = (await post(client, world.a, "companies", {"name": "A AB"}))["company"]
    task = await new_task(client, world.a, [("company", company["id"])])

    await as_user(app_conn, client, world.b.member)
    company_b = (await post(client, world.b, "companies", {"name": "B AB"}))["company"]
    url = f"/api/o/{world.b.slug}/tasks/{task['id']}"
    responses = [
        await client.get(url),
        await client.patch(
            url, json={"changes": [{"field": "title", "expected": task["title"], "value": "x"}]}
        ),
        await client.delete(url),
        await client.post(f"{url}/restore"),
        await client.post(f"{url}/complete"),
        await client.post(f"{url}/reopen"),
        await client.post(f"{url}/links", json={"entity_type": "company", "id": company_b["id"]}),
        await client.post(
            f"/api/o/{world.b.slug}/tasks",
            json={"title": "x", "links": [{"entity_type": "company", "id": company["id"]}]},
        ),
    ]
    assert [r.status_code for r in responses] == [404] * 8
    assert (
        await client.get(f"/api/o/{world.b.slug}/tasks", params={"company_id": company["id"]})
    ).json()["tasks"] == []
    async with in_context(owner_conn, org_id=world.b.id):
        with pytest.raises(Exception, match="task_links_task_fkey"):
            async with owner_conn.transaction():
                await owner_conn.execute(
                    "insert into task_links (organization_id, task_id, company_id)"
                    " values (%s, %s, %s)",
                    (world.b.id, task["id"], company_b["id"]),
                )

    db = Database(test_database.app_url, max_size=1)
    await db.open()
    try:
        async with system_tx(db, world.b.id) as conn:
            from types import SimpleNamespace

            ctx = SimpleNamespace(org=SimpleNamespace(id=world.b.id))
            assert await service.list_open_tasks(conn, ctx) == []  # type: ignore[arg-type]
        async with system_tx(db, world.a.id) as conn:
            ctx = SimpleNamespace(org=SimpleNamespace(id=world.a.id))
            assert [str(t["id"]) for t in await service.list_open_tasks(conn, ctx)] == [task["id"]]  # type: ignore[arg-type]
    finally:
        await db.close()

    await as_user(app_conn, client, world.a.reader)
    url = f"/api/o/{world.a.slug}/tasks/{task['id']}"
    readers = [
        await client.post(
            f"/api/o/{world.a.slug}/tasks",
            json={"title": "x", "links": [{"entity_type": "company", "id": company["id"]}]},
        ),
        await client.patch(
            url, json={"changes": [{"field": "title", "expected": task["title"], "value": "x"}]}
        ),
        await client.delete(url),
        await client.post(f"{url}/complete"),
        await client.post(f"{url}/reopen"),
        await client.post(f"{url}/links", json={"entity_type": "company", "id": company["id"]}),
    ]
    assert [r.status_code for r in readers] == [403] * 6
    assert (await client.get(url)).status_code == 200
    async with in_context(owner_conn, org_id=world.a.id):
        cur = await owner_conn.execute(
            "select count(*) as n from audit_log where organization_id = %s"
            " and action = 'http.request' and route like '%%/tasks%%' and outcome = 'success'",
            (world.a.id,),
        )
        assert (await cur.fetchone() or {})["n"] == 1
