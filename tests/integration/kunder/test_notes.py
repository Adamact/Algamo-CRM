"""Notes and related-record events (#40)."""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import httpx
import pytest

from crm.core.db import Database
from crm.kunder.templates import seed_kunder_defaults
from crm.tenant.tx import system_tx
from integration.conftest import AppConnection, HarnessDatabase
from integration.isolation.schema_checks import table_violations
from integration.tenancy import in_context
from integration.test_members import Org, as_user, make_org

pytestmark = pytest.mark.integration


def doc(*paragraphs: str) -> dict[str, Any]:
    return {
        "type": "doc",
        "content": [
            {"type": "paragraph", "content": [{"type": "text", "text": p}]} for p in paragraphs
        ],
    }


@dataclass(frozen=True)
class World:
    a: Org
    b: Org


@pytest.fixture
async def world(owner_conn: AppConnection, test_database: HarnessDatabase) -> AsyncIterator[World]:
    a = await make_org(owner_conn, "Anteckningar A AB")
    b = await make_org(owner_conn, "Anteckningar B AB")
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


async def timeline(
    client: httpx.AsyncClient, org: Org, entity: str, record: str, **params: Any
) -> dict[str, Any]:
    response = await client.get(f"/api/o/{org.slug}/timeline/{entity}/{record}", params=params)
    assert response.status_code == 200, response.text
    return response.json()


async def test_tables_pass_the_isolation_schema_checks(owner_conn: AppConnection) -> None:
    for table in ("notes", "note_links"):
        assert await table_violations(owner_conn, "public", table) == [], table


async def test_a_note_on_a_person_and_their_company_shows_once_on_each(
    client: httpx.AsyncClient, app_conn: AppConnection, world: World
) -> None:
    await as_user(app_conn, client, world.a.member)
    company = (await post(client, world.a, "companies", {"name": "Möte AB"}))["company"]
    person = (
        await post(client, world.a, "people", {"first_name": "Åsa", "company_id": company["id"]})
    )["person"]

    note = (
        await post(
            client,
            world.a,
            "notes",
            {
                "title": "Möte om Attestro",
                "body": doc("Bra möte."),
                "links": [
                    {"entity_type": "person", "id": person["id"]},
                    {"entity_type": "company", "id": company["id"]},
                    {"entity_type": "company", "id": company["id"]},
                ],
            },
        )
    )["note"]

    for params in ({"person_id": person["id"]}, {"company_id": company["id"]}):
        listed = (await client.get(f"/api/o/{world.a.slug}/notes", params=params)).json()["notes"]
        assert [n["id"] for n in listed] == [note["id"]]
    assert len(note["links"]) == 2
    for entity, record in (("person", person["id"]), ("company", company["id"])):
        items = (await timeline(client, world.a, entity, record, kinds="note"))["items"]
        assert [(i["kind"], i["payload"]["title"]) for i in items] == [("note", "Möte om Attestro")]


async def test_the_body_is_sanitized_and_body_text_comes_from_the_server(
    client: httpx.AsyncClient, app_conn: AppConnection, world: World
) -> None:
    await as_user(app_conn, client, world.a.member)
    company = (await post(client, world.a, "companies", {"name": "Säker AB"}))["company"]
    body = {
        "type": "doc",
        "content": [
            {"type": "script", "content": [{"type": "text", "text": "alert(1)"}]},
            {"type": "image", "attrs": {"src": "x", "onerror": "alert(1)"}},
            {
                "type": "paragraph",
                "content": [
                    {
                        "type": "text",
                        "text": "länk",
                        "marks": [{"type": "link", "attrs": {"href": "javascript:alert(1)"}}],
                    }
                ],
            },
        ],
    }

    note = (
        await post(
            client,
            world.a,
            "notes",
            {
                "body": body,
                "body_text": "påhittad",
                "links": [{"entity_type": "company", "id": company["id"]}],
            },
        )
    )["note"]

    flat = str(note["body"])
    assert "script" not in flat and "onerror" not in flat and "javascript" not in flat
    assert note["preview"] == "alert(1)"


async def test_autosaves_merge_in_history_and_a_conflict_keeps_both_texts(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, world: World
) -> None:
    await as_user(app_conn, client, world.a.member)
    company = (await post(client, world.a, "companies", {"name": "Autospar AB"}))["company"]
    note = (
        await post(
            client,
            world.a,
            "notes",
            {"body": doc("v0"), "links": [{"entity_type": "company", "id": company["id"]}]},
        )
    )["note"]
    url = f"/api/o/{world.a.slug}/notes/{note['id']}"
    for version in range(1, 6):
        note = (
            await client.patch(
                url, json={"body": doc(f"v{version}"), "expected_updated_at": note["updated_at"]}
            )
        ).json()["note"]

    history = (await timeline(client, world.a, "note", note["id"], kinds="history"))["items"]
    updates = [i for i in history if i["payload"]["action"] == "updated"]
    assert len(updates) == 1 and updates[0]["payload"]["event_count"] == 5

    # Another user saved in between: 409 with their name; the server text stays theirs.
    current = (await client.get(url)).json()["note"]
    await as_user(app_conn, client, world.a.admin)
    await client.patch(
        url, json={"body": doc("admin"), "expected_updated_at": current["updated_at"]}
    )
    await as_user(app_conn, client, world.a.member)
    stale = await client.patch(
        url, json={"body": doc("member"), "expected_updated_at": current["updated_at"]}
    )
    assert (stale.status_code, stale.json()["error"]["code"]) == (409, "note_conflict")
    assert stale.json()["error"]["changed_by"]
    assert (await client.get(url)).json()["note"]["preview"] == "admin"


async def test_unlink_and_relink_keep_one_row_and_write_history(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, world: World
) -> None:
    await as_user(app_conn, client, world.a.member)
    company = (await post(client, world.a, "companies", {"name": "Länk AB"}))["company"]
    other = (await post(client, world.a, "companies", {"name": "Andra AB"}))["company"]
    note = (
        await post(
            client,
            world.a,
            "notes",
            {"body": doc("x"), "links": [{"entity_type": "company", "id": company["id"]}]},
        )
    )["note"]
    url = f"/api/o/{world.a.slug}/notes/{note['id']}/links"

    added = (
        await post(
            client,
            world.a,
            f"notes/{note['id']}/links",
            {"entity_type": "company", "id": other["id"]},
        )
    )["note"]
    link = next(link for link in added["links"] if link["record_id"] == other["id"])
    removed = (await client.delete(f"{url}/{link['id']}")).json()["note"]
    again = (
        await post(
            client,
            world.a,
            f"notes/{note['id']}/links",
            {"entity_type": "company", "id": other["id"]},
        )
    )["note"]

    assert len(removed["links"]) == 1 and len(again["links"]) == 2
    async with in_context(owner_conn, org_id=world.a.id):
        cur = await owner_conn.execute(
            "select count(*) as n from note_links where note_id = %s and company_id = %s",
            (note["id"], other["id"]),
        )
        assert await cur.fetchone() == {"n": 1}
        cur = await owner_conn.execute(
            "select action from record_events where entity_id = %s order by occurred_at",
            (link["id"],),
        )
        assert [r["action"] for r in await cur.fetchall()] == ["created", "deleted", "restored"]


async def test_related_events_reach_the_company_labelled_with_their_source(
    client: httpx.AsyncClient, app_conn: AppConnection, world: World
) -> None:
    await as_user(app_conn, client, world.a.member)
    company = (await post(client, world.a, "companies", {"name": "Moder AB"}))["company"]
    other = (await post(client, world.a, "companies", {"name": "Ny Arbetsgivare AB"}))["company"]
    person = (
        await post(
            client,
            world.a,
            "people",
            {"first_name": "Anna", "last_name": "Andersson", "company_id": company["id"]},
        )
    )["person"]
    [pipeline] = (await client.get(f"/api/o/{world.a.slug}/pipelines")).json()["pipelines"]
    stages = {s["key"]: s["id"] for s in pipeline["stages"]}
    deal = (
        await post(
            client,
            world.a,
            "deals",
            {
                "name": "Attestro 300",
                "company_id": company["id"],
                "primary_contact_id": person["id"],
            },
        )
    )["deal"]
    await post(
        client,
        world.a,
        f"deals/{deal['id']}/move",
        {"stage_id": stages["quote_sent"], "expected_updated_at": deal["updated_at"]},
    )
    await client.patch(
        f"/api/o/{world.a.slug}/people/{person['id']}",
        json={
            "changes": [
                {"field": "outreach_status", "expected": "not_contacted", "value": "contacted"}
            ]
        },
    )

    items = (await timeline(client, world.a, "company", company["id"], kinds="related"))["items"]
    by_field = {
        (i["payload"]["source_entity_type"], i["payload"]["field"]): i["payload"] for i in items
    }
    stage = by_field[("deal", "stage_id")]
    assert (stage["source_name"], stage["new_label"]) == ("Attestro 300", "Offert skickad")
    assert by_field[("person", "outreach_status")]["source_name"] == "Anna Andersson"
    # The contact's deals also show on the contact.
    on_person = (await timeline(client, world.a, "person", person["id"], kinds="related"))["items"]
    assert any(i["payload"]["field"] == "stage_id" for i in on_person)

    # Moving the contact to another company: "left" on the old, "joined" on the new.
    await client.patch(
        f"/api/o/{world.a.slug}/people/{person['id']}",
        json={
            "changes": [{"field": "company_id", "expected": company["id"], "value": other["id"]}]
        },
    )
    old = (await timeline(client, world.a, "company", company["id"], kinds="related"))["items"]
    new = (await timeline(client, world.a, "company", other["id"], kinds="related"))["items"]
    assert [i["payload"]["relation"] for i in old if i["payload"]["field"] == "company_id"] == [
        "left"
    ]
    assert [i["payload"]["relation"] for i in new if i["payload"]["field"] == "company_id"] == [
        "joined"
    ]


async def test_merged_sources_page_without_duplicates_or_gaps(
    client: httpx.AsyncClient, app_conn: AppConnection, world: World
) -> None:
    await as_user(app_conn, client, world.a.member)
    company = (await post(client, world.a, "companies", {"name": "Sidor AB"}))["company"]
    for index in range(6):
        await post(
            client,
            world.a,
            "notes",
            {"body": doc(f"n{index}"), "links": [{"entity_type": "company", "id": company["id"]}]},
        )
        await post(
            client, world.a, "people", {"first_name": f"P{index}", "company_id": company["id"]}
        )

    seen: list[str] = []
    cursor = None
    while True:
        params: dict[str, Any] = {"limit": 4}
        if cursor:
            params["cursor"] = cursor
        page = await timeline(client, world.a, "company", company["id"], **params)
        seen += [f"{i['kind']}:{i['id']}" for i in page["items"]]
        cursor = page["next_cursor"]
        if not cursor:
            break
    assert len(seen) == len(set(seen))
    assert sum(1 for s in seen if s.startswith("note:")) == 6
    assert sum(1 for s in seen if s.startswith("related:")) == 6


async def test_isolation_readers_and_audit(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, world: World
) -> None:
    await as_user(app_conn, client, world.a.member)
    company = (await post(client, world.a, "companies", {"name": "A AB"}))["company"]
    note = (
        await post(
            client,
            world.a,
            "notes",
            {"body": doc("hemligt"), "links": [{"entity_type": "company", "id": company["id"]}]},
        )
    )["note"]

    await as_user(app_conn, client, world.b.member)
    company_b = (await post(client, world.b, "companies", {"name": "B AB"}))["company"]
    assert (await client.get(f"/api/o/{world.b.slug}/notes/{note['id']}")).status_code == 404
    linked = await client.post(
        f"/api/o/{world.b.slug}/notes",
        json={"body": doc("x"), "links": [{"entity_type": "company", "id": company["id"]}]},
    )
    assert linked.status_code == 404
    listed = await client.get(f"/api/o/{world.b.slug}/notes", params={"company_id": company["id"]})
    assert listed.json()["notes"] == []
    async with in_context(owner_conn, org_id=world.b.id):
        with pytest.raises(Exception, match="note_links_note_fkey"):
            async with owner_conn.transaction():
                await owner_conn.execute(
                    "insert into note_links (organization_id, note_id, company_id)"
                    " values (%s, %s, %s)",
                    (world.b.id, note["id"], company_b["id"]),
                )

    await as_user(app_conn, client, world.a.reader)
    url = f"/api/o/{world.a.slug}/notes/{note['id']}"
    responses = [
        await client.post(
            f"/api/o/{world.a.slug}/notes",
            json={"body": doc("x"), "links": [{"entity_type": "company", "id": company["id"]}]},
        ),
        await client.patch(url, json={"title": "x", "expected_updated_at": note["updated_at"]}),
        await client.delete(url),
        await client.post(f"{url}/links", json={"entity_type": "company", "id": company["id"]}),
    ]
    assert [r.status_code for r in responses] == [403] * 4
    async with in_context(owner_conn, org_id=world.a.id):
        cur = await owner_conn.execute(
            "select count(*) as n from audit_log where organization_id = %s"
            " and action = 'http.request' and route like '%%/notes%%' and outcome = 'success'",
            (world.a.id,),
        )
        assert (await cur.fetchone() or {})["n"] == 1
