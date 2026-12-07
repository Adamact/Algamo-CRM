"""Task events on the timelines of the linked records (#95).

The events are read at read time from the task's own history through `task_links`; a
record linked later sees "Uppgiften kopplades hit" and only what happened after that.
"""

from typing import Any
from uuid import UUID

import httpx
import pytest

from crm.kunder.task_entity import load_tasks
from crm.timeline.sources import SourceQuery
from integration.conftest import AppConnection
from integration.kunder.test_tasks import World, new_task, post, timeline, world  # noqa: F401
from integration.tenancy import in_context
from integration.test_members import as_user

pytestmark = pytest.mark.integration


def _events(items: list[dict[str, Any]]) -> list[str]:
    return [item["payload"]["event"] for item in items]


async def test_every_event_on_each_linked_record_and_only_later_ones_after_a_link(
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    world: World,  # noqa: F811
) -> None:
    org = world.a
    await as_user(app_conn, client, org.admin)
    company = (await post(client, org, "companies", {"name": "Sponsor Exempel AB"}))["company"]
    deal = (
        await post(client, org, "deals", {"name": "Sponsoravtal 2027", "company_id": company["id"]})
    )["deal"]
    person = (
        await post(client, org, "people", {"first_name": "Åsa", "company_id": company["id"]})
    )["person"]
    task = await new_task(
        client,
        org,
        [("company", company["id"]), ("deal", deal["id"])],
        title="Posta sponsorinlägg",
        due_date="2026-12-10",
    )
    url = f"/api/o/{org.slug}/tasks/{task['id']}"

    async def change(field: str, expected: Any, value: Any) -> None:
        response = await client.patch(
            url, json={"changes": [{"field": field, "expected": expected, "value": value}]}
        )
        assert response.status_code == 200, response.text

    await change("due_date", "2026-12-10", "2026-12-17")
    assert (await client.post(f"{url}/complete")).status_code == 200
    assert (await client.post(f"{url}/reopen")).status_code == 200
    # Linked to a third record now: it sees this and what follows, not the above.
    linked = await client.post(f"{url}/links", json={"entity_type": "person", "id": person["id"]})
    assert linked.status_code in (200, 201), linked.text
    await change("assignee_user_id", str(org.admin), str(org.member))
    await change("due_date", "2026-12-17", None)
    assert (await client.delete(url)).status_code in (200, 204)
    assert (await client.post(f"{url}/restore")).status_code == 200

    later = ["restored", "deleted", "due_date", "reassigned"]
    everything = [*later, "reopened", "completed", "due_date", "created"]
    for entity, record in (("company", company["id"]), ("deal", deal["id"])):
        items = await timeline(client, org, entity, record, kinds="task")
        assert _events(items) == everything, entity
    on_person = await timeline(client, org, "person", person["id"], kinds="task")
    assert _events(on_person) == [*later, "linked"]

    by_event = {item["payload"]["event"]: item for item in on_person}
    assert all(item["payload"]["title"] == "Posta sponsorinlägg" for item in on_person)
    assert by_event["reassigned"]["payload"]["assignee_user_id"] == str(org.member)
    assert by_event["reassigned"]["payload"]["assignee_name"]
    assert by_event["due_date"]["payload"]["due_date"] is None  # removed
    assert by_event["linked"]["actor"]["user_id"] == str(org.admin)
    on_company = await timeline(client, org, "company", company["id"], kinds="task")
    moved = [i for i in on_company if i["payload"]["event"] == "due_date"]
    assert [i["payload"]["due_date"] for i in moved] == [None, "2026-12-17"]

    # Unlinked: the record no longer shows the task at all.
    link = next(
        item
        for item in (await client.get(url)).json()["task"]["links"]
        if item["entity_type"] == "person"
    )
    removed = await client.delete(f"{url}/links/{link['id']}")
    assert removed.status_code in (200, 204), removed.text
    assert await timeline(client, org, "person", person["id"], kinds="task") == []

    # Linked again (the old link row comes back): "kopplades hit" once more, and nothing
    # of what happened while it was unlinked.
    await change("title", "Posta sponsorinlägg", "Posta två inlägg")
    again = await client.post(f"{url}/links", json={"entity_type": "person", "id": person["id"]})
    assert again.status_code in (200, 201), again.text
    assert _events(await timeline(client, org, "person", person["id"], kinds="task")) == ["linked"]
    assert (await client.post(f"{url}/complete")).status_code == 200
    relinked = await timeline(client, org, "person", person["id"], kinds="task")
    assert _events(relinked) == ["completed", "linked"]
    assert relinked[0]["payload"]["title"] == "Posta två inlägg"


async def test_paging_returns_each_event_once(
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    world: World,  # noqa: F811
) -> None:
    org = world.a
    await as_user(app_conn, client, org.member)
    company = (await post(client, org, "companies", {"name": "Sidor Exempel AB"}))["company"]
    for n in range(3):
        task = await new_task(client, org, [("company", company["id"])], title=f"Uppgift {n}")
        done = await client.post(f"/api/o/{org.slug}/tasks/{task['id']}/complete")
        assert done.status_code == 200
    seen: list[str] = []
    cursor: str | None = None
    while True:
        params: dict[str, Any] = {"kinds": "task", "limit": 2}
        if cursor:
            params["cursor"] = cursor
        response = await client.get(
            f"/api/o/{org.slug}/timeline/company/{company['id']}", params=params
        )
        assert response.status_code == 200, response.text
        body = response.json()
        seen += [item["id"] for item in body["items"]]
        cursor = body.get("next_cursor")
        if not cursor:
            break
    assert len(seen) == 6 and len(set(seen)) == 6


async def test_another_organizations_record_id_gives_no_task_events(
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    owner_conn: AppConnection,
    world: World,  # noqa: F811
) -> None:
    a, b = world.a, world.b
    await as_user(app_conn, client, b.member)
    company_b = (await post(client, b, "companies", {"name": "Annan Exempel AB"}))["company"]
    await new_task(client, b, [("company", company_b["id"])], title="B:s uppgift")
    assert len(await timeline(client, b, "company", company_b["id"], kinds="task")) == 1

    # Through the API of organization A the record does not exist ...
    await as_user(app_conn, client, a.member)
    response = await client.get(
        f"/api/o/{a.slug}/timeline/company/{company_b['id']}", params={"kinds": "task"}
    )
    assert response.status_code == 404 or response.json()["items"] == []
    # ... and the source itself, asked for A with B's record id, finds nothing.
    async with in_context(owner_conn, org_id=a.id):
        items = await load_tasks(
            SourceQuery(
                conn=owner_conn,
                organization_id=a.id,
                entity_type="company",
                entity_id=UUID(company_b["id"]),
                before=None,
                limit=50,
            )
        )
    assert items == []
