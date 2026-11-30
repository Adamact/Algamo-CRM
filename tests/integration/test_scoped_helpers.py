"""The scoped SQL helpers, directly and through a fixture endpoint on org_router()."""

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

import httpx
import pytest
from fastapi import FastAPI
from psycopg import sql
from pydantic import BaseModel

from crm.core.errors import ApiError
from crm.tenant.context import OrgContextDep
from crm.tenant.routing import org_router
from crm.tenant.scoped import (
    StaleWriteError,
    fetch_one_scoped,
    insert_scoped,
    list_scoped,
    update_scoped,
)
from crm.tenant.tx import org_tx

from .conftest import AppConnection
from .tenancy import (
    add_member,
    create_from_template,
    create_org,
    create_user,
    drop_table,
    in_context,
    sign_in,
)

pytestmark = pytest.mark.integration


@dataclass(frozen=True)
class World:
    table: str
    a: UUID
    a_slug: str
    b: UUID
    b_slug: str
    user: UUID


class Rename(BaseModel):
    name: str
    expected_updated_at: datetime | None = None


def fixture_router(table: str):  # type: ignore[no-untyped-def]
    router = org_router()

    @router.post("/items")
    async def create(ctx: OrgContextDep, body: dict[str, object]) -> dict[str, str]:
        async with org_tx(ctx) as conn:
            row = await insert_scoped(conn, ctx, table, body)
        return {"id": str(row["id"]), "organization_id": str(row["organization_id"])}

    @router.get("/items")
    async def items(ctx: OrgContextDep) -> list[str]:
        async with org_tx(ctx) as conn:
            return [row["name"] for row in await list_scoped(conn, ctx, table, order_by=["name"])]

    @router.get("/items/{item_id}")
    async def item(ctx: OrgContextDep, item_id: UUID) -> dict[str, str]:
        async with org_tx(ctx) as conn:
            row = await fetch_one_scoped(conn, ctx, table, item_id)
        if row is None:
            raise ApiError(404, "not_found")
        return {"name": row["name"], "updated_at": row["updated_at"].isoformat()}

    @router.patch("/items/{item_id}")
    async def rename(ctx: OrgContextDep, item_id: UUID, body: Rename) -> dict[str, str]:
        async with org_tx(ctx) as conn:
            row = await update_scoped(
                conn,
                ctx,
                table,
                item_id,
                {"name": body.name},
                expected_updated_at=body.expected_updated_at,
            )
        if row is None:
            raise ApiError(404, "not_found")
        return {"name": row["name"]}

    return router


@pytest.fixture
async def world(
    app: FastAPI,
    client: httpx.AsyncClient,
    owner_conn: AppConnection,
    app_conn: AppConnection,
) -> AsyncIterator[World]:
    table = f"scoped_{uuid.uuid4().hex[:8]}"
    await create_from_template(owner_conn, table)
    a_slug, b_slug = f"org-{uuid.uuid4().hex[:10]}", f"org-{uuid.uuid4().hex[:10]}"
    a = await create_org(owner_conn, "Org A", a_slug)
    b = await create_org(owner_conn, "Org B", b_slug)
    user = await create_user(owner_conn)
    await add_member(owner_conn, a, user)
    await add_member(owner_conn, b, user)
    app.include_router(fixture_router(table), prefix="/api")
    await sign_in(app_conn, client, user)
    try:
        yield World(table, a, a_slug, b, b_slug, user)
    finally:
        await drop_table(owner_conn, table)


async def test_insert_ignores_organization_id_in_values(
    client: httpx.AsyncClient, world: World
) -> None:
    response = await client.post(
        f"/api/o/{world.a_slug}/items",
        json={"name": "Smuggel", "organization_id": str(world.b), "created_by_user_id": None},
    )

    assert response.status_code == 200
    assert response.json()["organization_id"] == str(world.a)
    assert (await client.get(f"/api/o/{world.a_slug}/items")).json() == ["Smuggel"]
    assert (await client.get(f"/api/o/{world.b_slug}/items")).json() == []


async def test_another_orgs_id_is_not_found(client: httpx.AsyncClient, world: World) -> None:
    created = await client.post(f"/api/o/{world.b_slug}/items", json={"name": "B:s rad"})
    b_item = created.json()["id"]

    assert (await client.get(f"/api/o/{world.b_slug}/items/{b_item}")).status_code == 200
    response = await client.get(f"/api/o/{world.a_slug}/items/{b_item}")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"
    renamed = await client.patch(f"/api/o/{world.a_slug}/items/{b_item}", json={"name": "Kapad"})
    assert renamed.status_code == 404


async def test_stale_update_is_409_and_writes_nothing(
    client: httpx.AsyncClient, world: World
) -> None:
    item = (await client.post(f"/api/o/{world.a_slug}/items", json={"name": "Original"})).json()
    url = f"/api/o/{world.a_slug}/items/{item['id']}"
    read = (await client.get(url)).json()

    first = await client.patch(
        url, json={"name": "Första", "expected_updated_at": read["updated_at"]}
    )
    assert first.status_code == 200

    second = await client.patch(
        url, json={"name": "Andra", "expected_updated_at": read["updated_at"]}
    )
    assert second.status_code == 409
    assert second.json()["error"]["code"] == "stale_write"
    assert (await client.get(url)).json()["name"] == "Första"


async def test_soft_deleted_rows_are_hidden(
    client: httpx.AsyncClient, world: World, owner_conn: AppConnection
) -> None:
    item = (await client.post(f"/api/o/{world.a_slug}/items", json={"name": "Snart borta"})).json()
    async with in_context(owner_conn, org_id=world.a):
        await owner_conn.execute(
            sql.SQL("update {} set deleted_at = now() where id = %s").format(
                sql.Identifier(world.table)
            ),
            (item["id"],),
        )

    assert (await client.get(f"/api/o/{world.a_slug}/items")).json() == []
    assert (await client.get(f"/api/o/{world.a_slug}/items/{item['id']}")).status_code == 404


async def test_insert_and_update_record_the_user(
    client: httpx.AsyncClient, world: World, owner_conn: AppConnection
) -> None:
    item = (await client.post(f"/api/o/{world.a_slug}/items", json={"name": "Spårad"})).json()
    await client.patch(f"/api/o/{world.a_slug}/items/{item['id']}", json={"name": "Ändrad"})

    async with in_context(owner_conn, org_id=world.a):
        cur = await owner_conn.execute(
            sql.SQL("select created_by_user_id, updated_by_user_id from {} where id = %s").format(
                sql.Identifier(world.table)
            ),
            (item["id"],),
        )
        row = await cur.fetchone()
    assert row == {"created_by_user_id": world.user, "updated_by_user_id": world.user}


def test_stale_write_error_is_a_409_api_error() -> None:
    error = StaleWriteError()

    assert (error.status, error.code) == (409, "stale_write")
