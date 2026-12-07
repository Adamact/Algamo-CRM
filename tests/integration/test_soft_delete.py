"""Soft delete and restore through the API, on a registered fixture parent/child pair."""

import asyncio
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import httpx
import psycopg
import pytest
from psycopg import sql
from psycopg.rows import dict_row

from crm.entities.registry import REGISTRY, EntityType, FieldSpec, ParentRef

from .conftest import ADMIN_URL, AppConnection, HarnessDatabase, url_for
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
class Pair:
    """A fixture organization with a parent and a child entity type."""

    org: uuid.UUID
    slug: str
    parent: str  # entity type == table name
    child: str
    admin: uuid.UUID
    member: uuid.UUID
    other_member: uuid.UUID


async def make_pair(owner: AppConnection) -> tuple[str, str]:
    suffix = uuid.uuid4().hex[:8]
    parent, child = f"tparent_{suffix}", f"tchild_{suffix}"
    await create_from_template(owner, parent)
    await create_from_template(owner, child)
    await owner.execute(
        sql.SQL(
            "alter table {child} add column parent_id uuid,"
            " add foreign key (organization_id, parent_id)"
            " references {parent} (organization_id, id)"
        ).format(child=sql.Identifier(child), parent=sql.Identifier(parent))
    )
    for table in (parent, child):
        await owner.execute("select crm_track_history(%s::regclass, %s)", (table, table))
        REGISTRY.register(
            EntityType(
                entity_type=table,
                table=table,
                label_key=f"entities.{table}",
                display_sql="name",
                href_template="/o/{org_slug}/test/{id}",
                fields={"name": FieldSpec("fields.test.name", "text")},
                parent_refs=(ParentRef("parent_id", parent),) if table == child else (),
                unique_constraints={f"{table}_organization_id_name_key": ("name",)},
                soft_deletable=True,
                generic_trash=True,
            )
        )
    return parent, child


async def drop_pair(owner: AppConnection, parent: str, child: str) -> None:
    for table in (child, parent):
        REGISTRY.unregister(table)
        await drop_table(owner, table)


@pytest.fixture
async def pair(
    owner_conn: AppConnection, app_conn: AppConnection, client: httpx.AsyncClient
) -> AsyncIterator[Pair]:
    parent, child = await make_pair(owner_conn)
    slug = f"org-{uuid.uuid4().hex[:10]}"
    org = await create_org(owner_conn, "Papperskorg AB", slug)
    admin, member, other = [await create_user(owner_conn) for _ in range(3)]
    await add_member(owner_conn, org, admin, role="admin")
    await add_member(owner_conn, org, member, role="member")
    await add_member(owner_conn, org, other, role="member")
    await sign_in(app_conn, client, member)
    try:
        yield Pair(org, slug, parent, child, admin, member, other)
    finally:
        await drop_pair(owner_conn, parent, child)


async def insert(
    app: AppConnection, org: uuid.UUID, table: str, name: str, parent_id: uuid.UUID | None = None
) -> uuid.UUID:
    columns = ["organization_id", "name"] + (["parent_id"] if parent_id else [])
    values = [org, name] + ([parent_id] if parent_id else [])
    async with in_context(app, org_id=org):
        cur = await app.execute(
            sql.SQL("insert into {} ({}) values ({}) returning id").format(
                sql.Identifier(table),
                sql.SQL(", ").join(map(sql.Identifier, columns)),
                sql.SQL(", ").join(sql.Placeholder() * len(values)),
            ),
            values,
        )
        row = await cur.fetchone()
    assert row is not None
    record_id: uuid.UUID = row["id"]
    return record_id


async def as_user(app: AppConnection, client: httpx.AsyncClient, user: uuid.UUID) -> None:
    client.cookies.clear()
    await sign_in(app, client, user)


def url(pair: Pair, entity_type: str, action: str) -> str:
    return f"/api/o/{pair.slug}/records/{entity_type}/{action}"


async def live_names(owner: AppConnection, pair: Pair, table: str) -> list[str]:
    async with in_context(owner, org_id=pair.org):
        cur = await owner.execute(
            sql.SQL("select name from {} where deleted_at is null order by name").format(
                sql.Identifier(table)
            )
        )
        return [row["name"] for row in await cur.fetchall()]


async def history(owner: AppConnection, pair: Pair, record_id: uuid.UUID) -> list[str]:
    async with in_context(owner, org_id=pair.org):
        cur = await owner.execute(
            "select action from record_events where entity_id = %s order by occurred_at, action",
            (record_id,),
        )
        return [row["action"] for row in await cur.fetchall()]


async def test_delete_hides_and_restore_brings_back(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, pair: Pair
) -> None:
    record = await insert(app_conn, pair.org, pair.parent, "Örebro Bygg AB")

    deleted = await client.post(url(pair, pair.parent, "delete"), json={"ids": [str(record)]})
    assert deleted.json() == {"deleted": 1}
    assert await live_names(owner_conn, pair, pair.parent) == []

    restored = await client.post(url(pair, pair.parent, "restore"), json={"ids": [str(record)]})
    assert restored.json() == {"restored": [str(record)], "failed": []}
    assert await live_names(owner_conn, pair, pair.parent) == ["Örebro Bygg AB"]
    assert await history(owner_conn, pair, record) == ["created", "deleted", "restored"]


async def test_deleting_twice_and_concurrently_writes_one_event(
    owner_conn: AppConnection, app_conn: AppConnection, test_database: HarnessDatabase, pair: Pair
) -> None:
    record = await insert(app_conn, pair.org, pair.parent, "Dubbel AB")

    async def delete_once() -> int:
        conn = await psycopg.AsyncConnection.connect(test_database.app_url, row_factory=dict_row)
        async with conn, in_context(conn, org_id=pair.org, user_id=pair.member):
            cur = await conn.execute(
                sql.SQL(
                    "update {} set deleted_at = now(), deleted_by_user_id = %s"
                    " where organization_id = %s and id = %s and deleted_at is null"
                ).format(sql.Identifier(pair.parent)),
                (pair.member, pair.org, record),
            )
            # Hold the row lock so the other updates wait and then re-check deleted_at.
            await asyncio.sleep(0.2)
            return cur.rowcount

    counts = await asyncio.gather(delete_once(), delete_once(), delete_once())

    assert sorted(counts) == [0, 0, 1]
    assert (await history(owner_conn, pair, record)).count("deleted") == 1


async def test_member_restores_own_deletions_only_and_admin_any(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, pair: Pair
) -> None:
    mine = await insert(app_conn, pair.org, pair.parent, "Min post")
    theirs = await insert(app_conn, pair.org, pair.parent, "Deras post")
    await client.post(url(pair, pair.parent, "delete"), json={"ids": [str(mine)]})
    await as_user(app_conn, client, pair.other_member)
    await client.post(url(pair, pair.parent, "delete"), json={"ids": [str(theirs)]})

    await as_user(app_conn, client, pair.member)
    refused = await client.post(url(pair, pair.parent, "restore"), json={"ids": [str(theirs)]})
    assert refused.status_code == 403
    allowed = await client.post(url(pair, pair.parent, "restore"), json={"ids": [str(mine)]})
    assert allowed.status_code == 200

    await as_user(app_conn, client, pair.admin)
    by_admin = await client.post(url(pair, pair.parent, "restore"), json={"ids": [str(theirs)]})
    assert by_admin.json()["restored"] == [str(theirs)]


async def test_restore_conflict_changes_nothing(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, pair: Pair
) -> None:
    old = await insert(app_conn, pair.org, pair.parent, "Örebro Bygg AB")
    await client.post(url(pair, pair.parent, "delete"), json={"ids": [str(old)]})
    active = await insert(app_conn, pair.org, pair.parent, "Örebro Bygg AB")

    response = await client.post(url(pair, pair.parent, "restore"), json={"ids": [str(old)]})

    assert response.status_code == 409
    error = response.json()["error"]
    assert (error["code"], error["field"], error["active_id"]) == (
        "restore_conflict",
        "name",
        str(active),
    )
    assert await history(owner_conn, pair, old) == ["created", "deleted"]


async def test_bulk_restore_reports_each_failure(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, pair: Pair
) -> None:
    clash = await insert(app_conn, pair.org, pair.parent, "Krock AB")
    fine = await insert(app_conn, pair.org, pair.parent, "Fin AB")
    await client.post(url(pair, pair.parent, "delete"), json={"ids": [str(clash), str(fine)]})
    await insert(app_conn, pair.org, pair.parent, "Krock AB")

    response = await client.post(
        url(pair, pair.parent, "restore"), json={"ids": [str(clash), str(fine)]}
    )

    assert response.status_code == 200
    body = response.json()
    assert body["restored"] == [str(fine)]
    assert [(f["id"], f["code"]) for f in body["failed"]] == [(str(clash), "restore_conflict")]


async def test_parent_in_trash_asks_then_restores_both_or_only_the_child(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, pair: Pair
) -> None:
    async def setup() -> tuple[uuid.UUID, uuid.UUID]:
        parent = await insert(app_conn, pair.org, pair.parent, f"Förälder {uuid.uuid4().hex[:4]}")
        child = await insert(app_conn, pair.org, pair.child, f"Barn {uuid.uuid4().hex[:4]}", parent)
        await client.post(url(pair, pair.child, "delete"), json={"ids": [str(child)]})
        await client.post(url(pair, pair.parent, "delete"), json={"ids": [str(parent)]})
        return parent, child

    parent, child = await setup()
    asked = await client.post(url(pair, pair.child, "restore"), json={"ids": [str(child)]})
    assert asked.status_code == 409
    error = asked.json()["error"]
    assert (error["code"], error["parent_id"], error["parent_type"]) == (
        "needs_parent_restore",
        str(parent),
        pair.parent,
    )
    assert error["parent_name"].startswith("Förälder")

    both = await client.post(
        url(pair, pair.child, "restore"), json={"ids": [str(child)], "restore_parents": True}
    )
    assert both.json()["restored"] == [str(child)]
    assert "restored" in await history(owner_conn, pair, parent)

    parent2, child2 = await setup()
    only = await client.post(
        url(pair, pair.child, "restore"), json={"ids": [str(child2)], "restore_parents": False}
    )
    assert only.json()["restored"] == [str(child2)]
    assert "restored" not in await history(owner_conn, pair, parent2)


async def test_other_orgs_ids_and_unknown_types(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, pair: Pair
) -> None:
    other_org = await create_org(owner_conn)
    foreign = await insert(app_conn, other_org, pair.parent, "Främmande AB")

    deleted = await client.post(url(pair, pair.parent, "delete"), json={"ids": [str(foreign)]})
    assert deleted.json() == {"deleted": 0}
    async with in_context(owner_conn, org_id=other_org):
        cur = await owner_conn.execute(
            sql.SQL("select deleted_at from {}").format(sql.Identifier(pair.parent))
        )
        assert await cur.fetchall() == [{"deleted_at": None}]

    restored = await client.post(url(pair, pair.parent, "restore"), json={"ids": [str(foreign)]})
    assert restored.json() == {"restored": [], "failed": []}
    unknown = await client.post(url(pair, "nope", "delete"), json={"ids": [str(foreign)]})
    assert unknown.status_code == 404
    not_deletable = await client.post(
        url(pair, "membership", "delete"), json={"ids": [str(foreign)]}
    )
    assert not_deletable.status_code == 404


async def test_read_only_cannot_delete_and_requests_are_audited(
    client: httpx.AsyncClient,
    owner_conn: AppConnection,
    app_conn: AppConnection,
    test_database: HarnessDatabase,
    pair: Pair,
) -> None:
    record = await insert(app_conn, pair.org, pair.parent, "Skyddad AB")
    reader = await create_user(owner_conn)
    await add_member(owner_conn, pair.org, reader, role="read_only")
    await as_user(app_conn, client, reader)

    refused = await client.post(url(pair, pair.parent, "delete"), json={"ids": [str(record)]})
    await as_user(app_conn, client, pair.member)
    accepted = await client.post(url(pair, pair.parent, "delete"), json={"ids": [str(record)]})

    assert refused.status_code == 403
    with psycopg.connect(
        url_for(ADMIN_URL, test_database.name), row_factory=dict_row, autocommit=True
    ) as admin:
        outcomes: list[Any] = [
            admin.execute(
                "select outcome from audit_log where request_id = %s",
                (response.headers["x-request-id"],),
            ).fetchall()
            for response in (refused, accepted)
        ]
    assert outcomes == [[{"outcome": "denied"}], [{"outcome": "success"}]]
