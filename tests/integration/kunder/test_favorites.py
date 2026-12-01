"""Favorites (#43)."""

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import httpx
import pytest

from crm.core.db import Database
from crm.kunder.templates import seed_kunder_defaults
from crm.tenant.tx import system_tx
from integration.conftest import AppConnection, HarnessDatabase
from integration.test_members import Org, as_user, make_org

pytestmark = pytest.mark.integration


@dataclass(frozen=True)
class World:
    a: Org
    b: Org


@pytest.fixture
async def world(owner_conn: AppConnection, test_database: HarnessDatabase) -> AsyncIterator[World]:
    a = await make_org(owner_conn, "Favorit A AB")
    b = await make_org(owner_conn, "Favorit B AB")
    db = Database(test_database.app_url, max_size=1)
    await db.open()
    try:
        for org in (a, b):
            async with system_tx(db, org.id) as conn:
                await seed_kunder_defaults(conn, org.id, "sales_b2b")
    finally:
        await db.close()
    yield World(a, b)


async def company(client: httpx.AsyncClient, org: Org, name: str) -> str:
    response = await client.post(f"/api/o/{org.slug}/companies", json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()["company"]["id"]


async def star(
    client: httpx.AsyncClient, org: Org, target_type: str, target_id: str
) -> httpx.Response:
    return await client.post(
        f"/api/o/{org.slug}/favorites", json={"target_type": target_type, "target_id": target_id}
    )


async def favorites(client: httpx.AsyncClient, org: Org) -> list[dict[str, Any]]:
    response = await client.get(f"/api/o/{org.slug}/favorites")
    assert response.status_code == 200, response.text
    return response.json()["favorites"]


async def test_favorites_are_personal_idempotent_and_ordered(
    client: httpx.AsyncClient, app_conn: AppConnection, world: World
) -> None:
    org = world.a
    await as_user(app_conn, client, org.member)
    ids = [await company(client, org, name) for name in ("Ett AB", "Två AB", "Tre AB")]
    for target in ids:
        assert (await star(client, org, "company", target)).status_code == 201
    assert (await star(client, org, "company", ids[0])).status_code == 201

    listed = await favorites(client, org)
    assert [f["name"] for f in listed] == ["Ett AB", "Två AB", "Tre AB"]

    # Drag "Tre AB" first, then "Ett AB" after "Två AB".
    moved = await client.post(
        f"/api/o/{org.slug}/favorites/{listed[2]['id']}/move", json={"before_id": listed[0]["id"]}
    )
    assert [f["name"] for f in moved.json()["favorites"]] == ["Tre AB", "Ett AB", "Två AB"]
    await client.post(
        f"/api/o/{org.slug}/favorites/{listed[0]['id']}/move", json={"after_id": listed[1]["id"]}
    )
    assert [f["name"] for f in await favorites(client, org)] == ["Tre AB", "Två AB", "Ett AB"]

    # The reader (Läsare) has their own, empty list and can star too.
    await as_user(app_conn, client, org.reader)
    assert await favorites(client, org) == []
    assert (await star(client, org, "company", ids[1])).status_code == 201
    assert [f["name"] for f in await favorites(client, org)] == ["Två AB"]
    other = listed[0]["id"]
    assert (await client.delete(f"/api/o/{org.slug}/favorites/{other}")).status_code == 404


async def test_unstar_and_restar_restore_the_row(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, world: World
) -> None:
    org = world.a
    await as_user(app_conn, client, org.member)
    target = await company(client, org, "Stjärna AB")
    first = (await star(client, org, "company", target)).json()["id"]
    assert (await client.delete(f"/api/o/{org.slug}/favorites/{first}")).status_code == 204
    assert await favorites(client, org) == []
    again = (await star(client, org, "company", target)).json()["id"]
    assert again == first


async def test_a_deleted_target_is_hidden_and_returns_in_place(
    client: httpx.AsyncClient, app_conn: AppConnection, world: World
) -> None:
    org = world.a
    await as_user(app_conn, client, org.member)
    ids = [await company(client, org, name) for name in ("Först AB", "Mitten AB", "Sist AB")]
    for target in ids:
        await star(client, org, "company", target)

    deleted = await client.post(f"/api/o/{org.slug}/records/company/delete", json={"ids": [ids[1]]})
    assert deleted.status_code == 200, deleted.text
    assert [f["name"] for f in await favorites(client, org)] == ["Först AB", "Sist AB"]
    restored = await client.post(
        f"/api/o/{org.slug}/records/company/restore", json={"ids": [ids[1]]}
    )
    assert restored.status_code == 200, restored.text
    assert [f["name"] for f in await favorites(client, org)] == ["Först AB", "Mitten AB", "Sist AB"]


async def test_private_views_of_others_and_other_orgs_cannot_be_starred(
    client: httpx.AsyncClient, app_conn: AppConnection, world: World
) -> None:
    await as_user(app_conn, client, world.b.member)
    b_company = await company(client, world.b, "B AB")

    await as_user(app_conn, client, world.a.member)
    view = (
        await client.post(
            f"/api/o/{world.a.slug}/views",
            json={
                "object_type": "company",
                "name": "Min vy",
                "visibility": "private",
                "config": {},
            },
        )
    ).json()["view"]
    assert (await star(client, world.a, "saved_view", view["id"])).status_code == 201
    assert [f["object_type"] for f in await favorites(client, world.a)] == ["company"]
    assert (await star(client, world.a, "company", b_company)).status_code == 404

    await as_user(app_conn, client, world.a.admin)
    assert (await star(client, world.a, "saved_view", view["id"])).status_code == 404
    # Switching organization shows that organization's favorites.
    assert await favorites(client, world.a) == []


async def test_the_list_is_one_query(
    client: httpx.AsyncClient, app_conn: AppConnection, world: World
) -> None:
    org = world.a
    await as_user(app_conn, client, org.member)
    for _ in range(5):
        await star(
            client,
            org,
            "company",
            await company(client, org, f"{uuid.uuid4().hex[:10]} AB"),
        )
    statements: list[str] = []
    from crm.kunder import favorites as service

    original = service.list_favorites

    async def counting(conn: Any, ctx: Any) -> list[dict[str, Any]]:
        execute = conn.execute

        async def record(query: Any, *args: Any, **kwargs: Any) -> Any:
            statements.append(str(query))
            return await execute(query, *args, **kwargs)

        conn.execute = record
        try:
            return await original(conn, ctx)
        finally:
            del conn.execute

    service.list_favorites = counting  # type: ignore[assignment]
    try:
        assert len(await favorites(client, org)) == 5
    finally:
        service.list_favorites = original  # type: ignore[assignment]
    assert len(statements) == 1
