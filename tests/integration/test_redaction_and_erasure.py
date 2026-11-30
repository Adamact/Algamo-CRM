"""GDPR redaction and the audited hard delete (#19)."""

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass

import pytest
from psycopg import errors, sql

from .conftest import AppConnection
from .tenancy import create_from_template, create_org, drop_table, in_context

pytestmark = pytest.mark.integration


@dataclass(frozen=True)
class World:
    table: str
    a: uuid.UUID
    b: uuid.UUID
    a_items: tuple[uuid.UUID, uuid.UUID]
    b_item: uuid.UUID


@pytest.fixture
async def world(owner_conn: AppConnection, app_conn: AppConnection) -> AsyncIterator[World]:
    table = f"gdpr_{uuid.uuid4().hex[:8]}"
    await create_from_template(owner_conn, table)
    a, b = await create_org(owner_conn), await create_org(owner_conn)
    insert = sql.SQL("insert into {} (organization_id, name) values (%s, %s) returning id").format(
        sql.Identifier(table)
    )
    rename = sql.SQL("update {} set name = %s where id = %s").format(sql.Identifier(table))
    ids = []
    for org, name in ((a, "Anna Berg"), (a, "Bo Ek"), (b, "Anna Berg")):
        async with in_context(app_conn, org_id=org):
            cur = await app_conn.execute(insert, (org, name))
            row = await cur.fetchone()
            assert row is not None
            await app_conn.execute(rename, (f"{name} (ändrad)", row["id"]))
            await app_conn.execute(
                "insert into audit_log (organization_id, actor_type, action, target_type,"
                " target_id, metadata) values (%s, 'user', 'member.invited', 'example_item',"
                ' %s, \'{"note": "Anna"}\')',
                (org, row["id"]),
            )
        ids.append(row["id"])
    try:
        yield World(table, a, b, (ids[0], ids[1]), ids[2])
    finally:
        await drop_table(owner_conn, table)


async def _events(owner: AppConnection, org: uuid.UUID, entity: uuid.UUID) -> list[dict]:
    async with in_context(owner, org_id=org):
        cur = await owner.execute(
            "select action, old_value, new_value from record_events where entity_id = %s",
            (entity,),
        )
        return await cur.fetchall()


async def _audit(owner: AppConnection, org: uuid.UUID, action: str) -> list[dict]:
    async with in_context(owner, org_id=org):
        cur = await owner.execute(
            "select target_id, metadata from audit_log where organization_id = %s and action = %s",
            (org, action),
        )
        return await cur.fetchall()


async def test_redaction_touches_exactly_one_entity_in_one_org(
    owner_conn: AppConnection, app_conn: AppConnection, world: World
) -> None:
    target, other = world.a_items

    async with in_context(app_conn, org_id=world.a):
        cur = await app_conn.execute(
            "select crm_redact_entity_history(%s, 'example_item', %s, 'Begäran om radering')"
            " as counts",
            (world.a, target),
        )
        counts = (await cur.fetchone() or {})["counts"]

    assert counts == {"record_events": 2, "audit_rows": 1}
    for event in await _events(owner_conn, world.a, target):
        assert event["new_value"] in ({"redacted": True}, None)
        assert event["old_value"] in ({"redacted": True}, None)
    # Untouched: the other entity in A and the same name in B.
    assert any("Bo Ek" in str(e["new_value"]) for e in await _events(owner_conn, world.a, other))
    assert any(
        "Anna Berg" in str(e["new_value"]) for e in await _events(owner_conn, world.b, world.b_item)
    )
    invited = {
        r["target_id"]: r["metadata"] for r in await _audit(owner_conn, world.a, "member.invited")
    }
    assert invited[target] == {"redacted": True}
    assert invited[other] == {"note": "Anna"}
    [redacted] = await _audit(owner_conn, world.a, "gdpr.history_redacted")
    assert redacted["target_id"] == target
    assert redacted["metadata"]["reason"] == "Begäran om radering"


async def test_redaction_refuses_another_organization(
    app_conn: AppConnection, world: World
) -> None:
    with pytest.raises(errors.InsufficientPrivilege, match="does not match"):
        async with in_context(app_conn, org_id=world.a):
            await app_conn.execute(
                "select crm_redact_entity_history(%s, 'example_item', %s, 'x')",
                (world.b, world.b_item),
            )


async def test_erasure_deletes_exactly_one_row_with_history_and_audit(
    owner_conn: AppConnection, app_conn: AppConnection, world: World
) -> None:
    target, other = world.a_items

    async with in_context(app_conn, org_id=world.a):
        cur = await app_conn.execute(
            "select crm_hard_delete_for_erasure(%s::regclass, %s, %s, 'GDPR art. 17') as deleted",
            (world.table, world.a, target),
        )
        assert (await cur.fetchone() or {})["deleted"] is True

    async with in_context(owner_conn, org_id=world.a):
        cur = await owner_conn.execute(
            sql.SQL("select id from {}").format(sql.Identifier(world.table))
        )
        assert [row["id"] for row in await cur.fetchall()] == [other]
    assert [e["action"] for e in await _events(owner_conn, world.a, target)].count("erased") == 1
    [erased] = await _audit(owner_conn, world.a, "gdpr.record_erased")
    assert erased["target_id"] == target
    assert erased["metadata"] == {"reason": "GDPR art. 17", "table": world.table}


async def test_erasure_with_another_orgs_id_deletes_nothing(
    owner_conn: AppConnection, app_conn: AppConnection, world: World
) -> None:
    async with in_context(app_conn, org_id=world.a):
        cur = await app_conn.execute(
            "select crm_hard_delete_for_erasure(%s::regclass, %s, %s, 'x') as deleted,"
            " crm_hard_delete_for_erasure(%s::regclass, %s, %s, 'x') as deleted_b",
            (world.table, world.b, world.b_item, world.table, world.a, world.b_item),
        )
        row = await cur.fetchone()
    assert row == {"deleted": False, "deleted_b": False}

    async with in_context(owner_conn, org_id=world.b):
        cur = await owner_conn.execute(
            sql.SQL("select count(*) as n from {}").format(sql.Identifier(world.table))
        )
        assert await cur.fetchone() == {"n": 1}


async def test_the_erasure_flag_cannot_be_used_directly(
    app_conn: AppConnection, world: World
) -> None:
    # Only the definer function (owned by crm_owner) gets past the hard-delete block.
    with pytest.raises(errors.InsufficientPrivilege):
        async with in_context(app_conn, org_id=world.a):
            await app_conn.execute("select set_config('crm.erasure', 'on', true)")
            await app_conn.execute(
                sql.SQL("delete from {} where id = %s").format(sql.Identifier(world.table)),
                (world.a_items[0],),
            )
