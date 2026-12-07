"""The Uppgifter section of "Följ upp idag" (#95): open tasks due today or before, by the
same owner filter as the follow-ups, only when asked for ("Visa uppgifter"), never another
organization's."""

from datetime import date
from typing import Any

import pytest

from crm.core import clock
from integration.conftest import AppConnection
from integration.follow_ups.test_engine import World, build_world
from integration.follow_ups.test_queue_api import THURSDAY, Queue, queue, section, world  # noqa: F401
from integration.tenancy import add_member, in_context

pytestmark = pytest.mark.integration


async def _task(
    queue: Queue,  # noqa: F811
    world: World,  # noqa: F811
    title: str,
    due: date | None,
    *,
    assignee: Any = "me",
    links: list[tuple[str, Any]] | None = None,
) -> str:
    """A task over the API (a task needs a linked record: Cilla unless `links`)."""
    body: dict[str, Any] = {
        "title": title,
        "due_date": due.isoformat() if due else None,
        "links": [{"entity_type": e, "id": str(i)} for e, i in links or [("person", world.cilla)]],
    }
    if assignee != "me":
        body["assignee_user_id"] = str(assignee) if assignee else None
    response = await queue.client.post(f"{queue.base}/tasks", json=body)
    assert response.status_code == 201, response.text
    task_id: str = response.json()["task"]["id"]
    return task_id


def _titles(body: dict[str, Any]) -> list[str]:
    return [task["title"] for task in section(body, "tasks")["tasks"]]


async def test_my_tasks_due_today_or_before_and_everybodys_with_alla(
    queue: Queue,  # noqa: F811
    owner_conn: AppConnection,
    world: World,  # noqa: F811
) -> None:
    overdue = await _task(
        queue, world, "Ring tillbaka", date(2026, 12, 1), links=[("company", world.company)]
    )
    await _task(
        queue, world, "Posta sponsorinlägg", date(2026, 12, 3), links=[("deal", world.deal)]
    )
    await _task(queue, world, "Imorgon", date(2026, 12, 4))
    await _task(queue, world, "Utan datum", None)
    done = await _task(queue, world, "Redan klar", date(2026, 12, 2))
    assert (await queue.client.post(f"{queue.base}/tasks/{done}/complete")).status_code == 200
    await _task(queue, world, "Kollegans", date(2026, 12, 3), assignee=world.other_member)
    await _task(queue, world, "Ingens", date(2026, 12, 2), assignee=None)

    with clock.freeze(THURSDAY):
        without = await queue.get()
        mine = await queue.get(tasks="true")
        everybody = await queue.get(owner="all", tasks="true")
        theirs = await queue.get(owner=str(world.other_member), tasks="true")
        searched = await queue.get(tasks="true", q="SPONSOR")

    assert "tasks" not in [s["key"] for s in without["sections"]]
    keys = [s["key"] for s in mine["sections"]]
    assert keys.index("today") < keys.index("tasks") < keys.index("upcoming")
    assert _titles(mine) == ["Ring tillbaka", "Posta sponsorinlägg"]
    assert section(mine, "tasks")["count"] == 2 and section(mine, "tasks")["rows"] == []
    assert _titles(everybody) == ["Ring tillbaka", "Ingens", "Posta sponsorinlägg", "Kollegans"]
    assert _titles(theirs) == ["Kollegans"]
    assert _titles(searched) == ["Posta sponsorinlägg"]

    first = section(mine, "tasks")["tasks"][0]
    assert first["id"] == overdue and first["bucket"] == "overdue"
    assert [(link["entity_type"], link["deleted"]) for link in first["links"]] == [
        ("company", False)
    ]

    # A linked record in the Papperskorg is "(borttagen)" in the row: `deleted` is true.
    async with in_context(owner_conn, org_id=world.org):
        await owner_conn.execute("update deals set deleted_at = now() where id = %s", (world.deal,))
        name = (
            await (
                await owner_conn.execute(
                    "select name from companies where id = %s", (world.company,)
                )
            ).fetchone()
        )["name"]
    with clock.freeze(THURSDAY):
        after = await queue.get(tasks="true")
        by_company = await queue.get(tasks="true", q=name.lower())
    sponsor = next(t for t in section(after, "tasks")["tasks"] if t["title"].startswith("Posta"))
    assert sponsor["links"][0]["deleted"] is True
    assert _titles(by_company) == ["Ring tillbaka"]  # the linked company's name


async def test_completing_from_the_queue_removes_the_task_and_writes_history(
    queue: Queue,  # noqa: F811
    owner_conn: AppConnection,
    world: World,  # noqa: F811
) -> None:
    task = await _task(queue, world, "Skicka offert", date(2026, 12, 3))
    response = await queue.client.post(f"{queue.base}/tasks/{task}/complete")
    assert response.status_code == 200, response.text
    with clock.freeze(THURSDAY):
        body = await queue.get(tasks="true")
    assert _titles(body) == []
    async with in_context(owner_conn, org_id=world.org):
        cur = await owner_conn.execute(
            "select new_value #>> '{}' as value from record_events where organization_id = %s"
            " and entity_type = 'task' and entity_id = %s and field = 'status'",
            (world.org, task),
        )
        assert [r["value"] for r in await cur.fetchall()] == ["done"]


async def test_another_organizations_tasks_never_show(
    queue: Queue,  # noqa: F811
    owner_conn: AppConnection,
    world: World,  # noqa: F811
) -> None:
    """The member is in two organizations and has a task due today in the other one."""
    other = await build_world(owner_conn, "Annan Förening")
    await add_member(owner_conn, other.org, world.member, "member")
    async with in_context(owner_conn, org_id=other.org):
        cur = await owner_conn.execute(
            "insert into tasks (organization_id, title, due_date, assignee_user_id)"
            " values (%s, 'Annans uppgift', %s, %s) returning id",
            (other.org, date(2026, 12, 3), world.member),
        )
        theirs = (await cur.fetchone())["id"]
    mine = await _task(queue, world, "Min uppgift", date(2026, 12, 3))
    with clock.freeze(THURSDAY):
        bodies = [
            await queue.get(tasks="true"),
            await queue.get(owner="all", tasks="true"),
            await queue.get(owner=str(world.member), tasks="true"),
        ]
    for body in bodies:
        assert [t["id"] for t in section(body, "tasks")["tasks"]] == [mine]
        assert str(theirs) not in str(body)
