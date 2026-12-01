"""The record owner (Ansvarig) convention (#30), on a fixture ownable table."""

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass

import httpx
import pytest
from psycopg import errors, sql

from crm.core.db import Database
from crm.entities.ownership import count_owned_records, owned_record_counts, owner_filter
from crm.entities.registry import REGISTRY, EntityType, FieldSpec, Ownable
from crm.tenant.scoped import insert_scoped
from crm.tenant.tx import org_tx

from .conftest import AppConnection, HarnessDatabase
from .tenancy import add_member, create_from_template, create_user, drop_table, in_context
from .test_members import Org, as_user, make_org
from .test_tenant_tx import make_ctx

pytestmark = pytest.mark.integration


@dataclass(frozen=True)
class World:
    org: Org
    table: str


@pytest.fixture
async def world(owner_conn: AppConnection) -> AsyncIterator[World]:
    table = f"owned_{uuid.uuid4().hex[:8]}"
    await create_from_template(owner_conn, table)
    await owner_conn.execute("select crm_add_owner_column(%s::regclass)", (table,))
    # History under this entity type (the template uses "example_item").
    await owner_conn.execute("select crm_track_history(%s::regclass, %s)", (table, table))
    REGISTRY.register(
        EntityType(
            entity_type=table,
            table=table,
            label_key=f"entities.{table}",
            display_sql="name",
            href_template="/o/{org_slug}/test/{id}",
            fields={
                "name": FieldSpec("fields.test.name", "text"),
                "owner_user_id": FieldSpec("fields.common.owner.label", "user"),
            },
            ownable=Ownable(),
            soft_deletable=True,
        )
    )
    try:
        yield World(await make_org(owner_conn, "Ägande AB"), table)
    finally:
        REGISTRY.unregister(table)
        await drop_table(owner_conn, table)


async def insert(
    owner: AppConnection, world: World, name: str, owner_id: uuid.UUID | None
) -> uuid.UUID:
    async with in_context(owner, org_id=world.org.id):
        cur = await owner.execute(
            sql.SQL(
                "insert into {} (organization_id, name, owner_user_id) values (%s, %s, %s)"
                " returning id"
            ).format(sql.Identifier(world.table)),
            (world.org.id, name, owner_id),
        )
        row = await cur.fetchone()
    assert row is not None
    record: uuid.UUID = row["id"]
    return record


async def owner_of(owner: AppConnection, world: World, record: uuid.UUID) -> uuid.UUID | None:
    async with in_context(owner, org_id=world.org.id):
        cur = await owner.execute(
            sql.SQL("select owner_user_id from {} where id = %s").format(
                sql.Identifier(world.table)
            ),
            (record,),
        )
        row = await cur.fetchone()
    assert row is not None
    value: uuid.UUID | None = row["owner_user_id"]
    return value


async def test_an_owner_from_another_org_is_impossible_at_db_level(
    owner_conn: AppConnection, world: World
) -> None:
    other = await make_org(owner_conn, "Annan AB")

    with pytest.raises(errors.ForeignKeyViolation):
        await insert(owner_conn, world, "Fel ägare", other.member)
    # Null is allowed (no owner).
    assert await owner_of(owner_conn, world, await insert(owner_conn, world, "Ingen", None)) is None


async def test_set_owner_in_bulk_and_only_to_active_editing_members(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, world: World
) -> None:
    first = await insert(owner_conn, world, "Ett", world.org.admin)
    second = await insert(owner_conn, world, "Två", None)
    outsider = await create_user(owner_conn)
    gone = await create_user(owner_conn)
    await add_member(owner_conn, world.org.id, gone, status="deactivated")
    await as_user(app_conn, client, world.org.member)
    url = f"/api/o/{world.org.slug}/records/{world.table}/owner"

    ok = await client.post(
        url, json={"ids": [str(first), str(second)], "user_id": str(world.org.member)}
    )
    assert ok.json() == {"changed": 2}
    assert await owner_of(owner_conn, world, first) == world.org.member
    for target in (world.org.reader, gone, outsider):
        refused = await client.post(url, json={"ids": [str(first)], "user_id": str(target)})
        assert (refused.status_code, refused.json()["error"]["code"]) == (
            422,
            "owner_not_assignable",
        )
    cleared = await client.post(url, json={"ids": [str(first)], "user_id": None})
    assert cleared.json() == {"changed": 1}
    assert await owner_of(owner_conn, world, first) is None


async def test_a_reader_cannot_change_owners(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, world: World
) -> None:
    record = await insert(owner_conn, world, "Läses", world.org.member)
    await as_user(app_conn, client, world.org.reader)

    response = await client.post(
        f"/api/o/{world.org.slug}/records/{world.table}/owner",
        json={"ids": [str(record)], "user_id": str(world.org.admin)},
    )

    assert response.status_code == 403
    assert await owner_of(owner_conn, world, record) == world.org.member


async def test_new_records_default_to_their_creator(
    test_database: HarnessDatabase, owner_conn: AppConnection, world: World
) -> None:
    db = Database(test_database.app_url, max_size=1)
    await db.open()
    try:
        ctx = make_ctx(db, world.org.id, world.org.member)
        async with org_tx(ctx) as conn:
            mine = await insert_scoped(conn, ctx, world.table, {"name": "Min"})
            nobody = await insert_scoped(
                conn, ctx, world.table, {"name": "Import", "owner_user_id": None}
            )
    finally:
        await db.close()

    assert mine["owner_user_id"] == world.org.member
    assert nobody["owner_user_id"] is None


async def test_owner_changes_are_history_with_the_user_field(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, world: World
) -> None:
    record = await insert(owner_conn, world, "Historik", world.org.admin)
    await as_user(app_conn, client, world.org.admin)

    await client.post(
        f"/api/o/{world.org.slug}/records/{world.table}/owner",
        json={"ids": [str(record)], "user_id": str(world.org.member)},
    )

    async with in_context(owner_conn, org_id=world.org.id):
        cur = await owner_conn.execute(
            "select old_value, new_value, actor_user_id from record_events"
            " where entity_id = %s and field = 'owner_user_id'",
            (record,),
        )
        rows = await cur.fetchall()
    assert rows == [
        {
            "old_value": str(world.org.admin),
            "new_value": str(world.org.member),
            "actor_user_id": world.org.admin,
        }
    ]
    timeline = await client.get(f"/api/o/{world.org.slug}/timeline/{world.table}/{record}")
    assert timeline.status_code == 200
    users = timeline.json()["users"]
    assert str(world.org.member) in users and str(world.org.admin) in users


async def test_owner_filters_and_counts(
    test_database: HarnessDatabase, owner_conn: AppConnection, world: World
) -> None:
    org = world.org
    mine = await insert(owner_conn, world, "Min", org.member)
    admins = await insert(owner_conn, world, "Admins", org.admin)
    empty = await insert(owner_conn, world, "Tom", None)
    readers = await insert(owner_conn, world, "Läsares", org.member)
    # The member became a Läsare after owning "Läsares"... model with a separate person:
    leaver = await create_user(owner_conn)
    await add_member(owner_conn, org.id, leaver)
    inactive = await insert(owner_conn, world, "Lämnad", leaver)
    async with in_context(owner_conn, org_id=org.id):
        await owner_conn.execute(
            "update memberships set status = 'deactivated' where user_id = %s", (leaver,)
        )
    entity = REGISTRY.get(world.table)

    db = Database(test_database.app_url, max_size=1)
    await db.open()
    try:
        ctx = make_ctx(db, org.id, org.member)

        async def ids(fragment: sql.Composable) -> set[uuid.UUID]:
            async with org_tx(ctx) as conn:
                cur = await conn.execute(
                    sql.SQL("select id from {} where organization_id = %s and {}").format(
                        sql.Identifier(world.table), fragment
                    ),
                    (org.id,),
                )
                return {row["id"] for row in await cur.fetchall()}

        assert await ids(owner_filter(ctx, entity, "me")) == {mine, readers}
        assert await ids(owner_filter(ctx, entity, "user", org.admin)) == {admins}
        assert await ids(owner_filter(ctx, entity, "empty")) == {empty}
        assert await ids(owner_filter(ctx, entity, "inactive")) == {inactive}
        async with org_tx(ctx) as conn:
            assert await count_owned_records(conn, ctx, org.member) == 2
            counts = await owned_record_counts(conn, ctx, leaver)
            assert counts[world.table] == 1 and sum(counts.values()) == 1
    finally:
        await db.close()


async def test_assignable_lists_active_editing_members_only(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, world: World
) -> None:
    gone = await create_user(owner_conn)
    await add_member(owner_conn, world.org.id, gone, status="deactivated")
    await as_user(app_conn, client, world.org.reader)

    members = (await client.get(f"/api/o/{world.org.slug}/members/assignable")).json()["members"]

    ids = {m["id"] for m in members}
    assert ids == {str(world.org.owner), str(world.org.admin), str(world.org.member)}
    assert all(len(m["initials"]) <= 2 for m in members)
