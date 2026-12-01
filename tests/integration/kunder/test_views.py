"""Saved views (#43)."""

import json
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
from integration.test_members import Org, as_user, make_org

pytestmark = pytest.mark.integration


@dataclass(frozen=True)
class World:
    a: Org
    b: Org


@pytest.fixture
async def world(owner_conn: AppConnection, test_database: HarnessDatabase) -> AsyncIterator[World]:
    a = await make_org(owner_conn, "Vyer A AB")
    b = await make_org(owner_conn, "Vyer B AB")
    db = Database(test_database.app_url, max_size=1)
    await db.open()
    try:
        for org in (a, b):
            async with system_tx(db, org.id) as conn:
                await seed_kunder_defaults(conn, org.id, "sales_b2b")
                # Idempotent: a second run seeds nothing new.
                await seed_kunder_defaults(conn, org.id, "sales_b2b")
    finally:
        await db.close()
    yield World(a, b)


def config(**overrides: Any) -> dict[str, Any]:
    return {"version": 1, "search": "", "filters": [], "sorts": [], "columns": [], **overrides}


async def views(
    client: httpx.AsyncClient, org: Org, object_type: str = "company"
) -> list[dict[str, Any]]:
    response = await client.get(f"/api/o/{org.slug}/views", params={"object_type": object_type})
    assert response.status_code == 200, response.text
    return response.json()["views"]


async def create(client: httpx.AsyncClient, org: Org, **body: Any) -> httpx.Response:
    payload = {"object_type": "company", "visibility": "private", "config": config(), **body}
    return await client.post(f"/api/o/{org.slug}/views", json=payload)


async def test_tables_pass_the_isolation_schema_checks(owner_conn: AppConnection) -> None:
    for table in ("saved_views", "favorites"):
        assert await table_violations(owner_conn, "public", table) == [], table


async def test_seeded_views_and_mina_foretag_differs_per_member(
    client: httpx.AsyncClient, app_conn: AppConnection, world: World
) -> None:
    org = world.a
    await as_user(app_conn, client, org.admin)
    for owner, name in ((org.member, "Medlemmens AB"), (org.admin, "Adminens AB")):
        response = await client.post(
            f"/api/o/{org.slug}/companies", json={"name": name, "owner_user_id": str(owner)}
        )
        assert response.status_code == 201, response.text

    listed = await views(client, org)
    names = [v["name"] for v in listed]
    assert names[:2] == ["Alla företag", "Mina företag"]
    assert listed[0]["is_system"] and not listed[1]["is_system"]
    mina = listed[1]

    seen = {}
    for user in (org.member, org.admin):
        await as_user(app_conn, client, user)
        rows = (
            await client.get(
                f"/api/o/{org.slug}/records/company",
                params={"filters": json.dumps(mina["config"]["filters"])},
            )
        ).json()["rows"]
        seen[user] = [r["name"] for r in rows]
    assert seen == {org.member: ["Medlemmens AB"], org.admin: ["Adminens AB"]}


async def test_system_views_cannot_be_renamed_or_deleted(
    client: httpx.AsyncClient, app_conn: AppConnection, world: World
) -> None:
    await as_user(app_conn, client, world.a.owner)
    alla = (await views(client, world.a))[0]
    url = f"/api/o/{world.a.slug}/views/{alla['id']}"

    renamed = await client.patch(url, json={"name": "Alla"})
    private = await client.patch(url, json={"visibility": "private"})
    deleted = await client.delete(url)

    assert [r.status_code for r in (renamed, private, deleted)] == [409, 409, 409]
    assert {r.json()["error"]["code"] for r in (renamed, private, deleted)} == {"system_view"}
    # Its config can still be changed by an admin.
    changed = await client.patch(url, json={"config": config(search="AB")})
    assert changed.status_code == 200


async def test_private_views_are_invisible_to_other_members(
    client: httpx.AsyncClient, app_conn: AppConnection, world: World
) -> None:
    org = world.a
    await as_user(app_conn, client, org.member)
    created = await create(client, org, name="Grossister utan kontakt")
    assert created.status_code == 201, created.text
    view = created.json()["view"]
    url = f"/api/o/{org.slug}/views/{view['id']}"
    await client.patch(url, json={"config": config(search="gross")})

    await as_user(app_conn, client, org.admin)
    assert view["id"] not in [v["id"] for v in await views(client, org)]
    responses = [
        await client.patch(url, json={"name": "x"}),
        await client.delete(url),
        await client.get(f"{url}/history"),
        await client.post(f"{url}/duplicate"),
        await client.get(f"/api/o/{org.slug}/timeline/saved_view/{view['id']}"),
    ]
    assert [r.status_code for r in responses] == [404] * 5

    await as_user(app_conn, client, org.member)
    history = (await client.get(f"{url}/history")).json()["items"]
    fields = [c["field"] for i in history for c in i["payload"]["changes"]]
    assert "config" in fields


async def test_shared_view_rules_for_owner_admin_member_and_reader(
    client: httpx.AsyncClient, app_conn: AppConnection, world: World
) -> None:
    org = world.a
    await as_user(app_conn, client, org.reader)
    assert (await create(client, org, name="Läsarens vy")).status_code == 201
    shared = await create(client, org, name="Delad", visibility="organization")
    assert (shared.status_code, shared.json()["error"]["code"]) == (403, "forbidden")

    await as_user(app_conn, client, org.member)
    view = (
        await create(client, org, name="Offert skickad > 14 dagar", visibility="organization")
    ).json()["view"]
    assert view["can_edit"]
    duplicate = await create(
        client, org, name="offert skickad > 14 dagar", visibility="organization"
    )
    assert (duplicate.status_code, duplicate.json()["error"]["code"]) == (409, "view_name_taken")
    url = f"/api/o/{org.slug}/views/{view['id']}"

    await as_user(app_conn, client, org.reader)
    assert (await client.patch(url, json={"config": config()})).status_code == 403
    copy = await client.post(f"{url}/duplicate")
    assert copy.status_code == 201
    assert copy.json()["view"]["name"] == "Offert skickad > 14 dagar (kopia)"
    assert copy.json()["view"]["visibility"] == "private"

    await as_user(app_conn, client, org.admin)
    assert next(v for v in await views(client, org) if v["id"] == view["id"])["can_edit"]
    assert (await client.patch(url, json={"name": "Offerter > 14 dagar"})).status_code == 200
    assert (await client.delete(url)).status_code == 204
    assert view["id"] not in [v["id"] for v in await views(client, org)]


async def test_invalid_configs_are_rejected(
    client: httpx.AsyncClient, app_conn: AppConnection, world: World
) -> None:
    await as_user(app_conn, client, world.a.member)
    bad = [
        {"version": 2},
        config(filters=[{"field": "nope", "op": "is", "value": "x"}]),
        config(filters=[{"field": "name", "op": "gt", "value": 1}]),
        config(sorts=[{"field": "nope", "desc": False}]),
        config(columns=[{"key": "nope"}]),
        config(columns=[{"key": "name"}, {"key": "name"}]),
        config(extra=True),
    ]
    for index, item in enumerate(bad):
        response = await create(client, world.a, name=f"Fel {index}", config=item)
        assert response.status_code == 400, (item, response.text)
    good = config(
        filters=[{"field": "name", "op": "contains", "value": "AB"}],
        sorts=[{"field": "name", "desc": True}],
        columns=[{"key": "name", "width": 240, "visible": True}],
    )
    assert (await create(client, world.a, name="Bra", config=good)).status_code == 201


async def test_views_are_org_scoped(
    client: httpx.AsyncClient, app_conn: AppConnection, world: World
) -> None:
    await as_user(app_conn, client, world.b.owner)
    b_view = (await views(client, world.b))[0]

    await as_user(app_conn, client, world.a.owner)
    url = f"/api/o/{world.a.slug}/views/{b_view['id']}"
    assert b_view["id"] not in [v["id"] for v in await views(client, world.a)]
    assert (await client.patch(url, json={"config": config()})).status_code == 404
    assert (await client.get(f"{url}/history")).status_code == 404
