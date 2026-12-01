"""Field-level history written by the crm_track_changes trigger (#18)."""

import json
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import pytest
from psycopg import errors, sql

from crm.entities.registry import REGISTRY

from .conftest import AppConnection
from .tenancy import (
    add_member,
    create_from_template,
    create_org,
    create_user,
    drop_table,
    in_context,
)

pytestmark = pytest.mark.integration


@asynccontextmanager
async def acting(
    conn: AppConnection,
    org_id: uuid.UUID,
    *,
    user_id: uuid.UUID | None = None,
    actor_type: str = "user",
    source: str = "ui",
    request_id: str = "req-1",
) -> AsyncIterator[AppConnection]:
    async with conn.transaction():
        await conn.execute(
            "select set_config('app.org_id', %s, true), set_config('app.user_id', %s, true),"
            " set_config('app.actor_type', %s, true), set_config('app.source', %s, true),"
            " set_config('app.request_id', %s, true)",
            (str(org_id), str(user_id) if user_id else "", actor_type, source, request_id),
        )
        yield conn


async def events(
    owner: AppConnection, org_id: uuid.UUID, entity_id: uuid.UUID, **where: Any
) -> list[dict[str, Any]]:
    conditions = [sql.SQL("entity_id = %s")]
    params: list[Any] = [entity_id]
    for column, value in where.items():
        conditions.append(sql.SQL("{} = %s").format(sql.Identifier(column)))
        params.append(value)
    async with in_context(owner, org_id=org_id):
        cur = await owner.execute(
            sql.SQL("select * from record_events where {} order by occurred_at, id").format(
                sql.SQL(" and ").join(conditions)
            ),
            params,
        )
        return await cur.fetchall()


@pytest.fixture
async def tracked_table(owner_conn: AppConnection) -> AsyncIterator[str]:
    """A table from the org-scoped template with history attached."""
    table = f"hist_{uuid.uuid4().hex[:8]}"
    await create_from_template(owner_conn, table)
    await owner_conn.execute(
        "select crm_track_history(%s::regclass, 'example_item', exclude => '{name_secret}')",
        (table,),
    )
    try:
        yield table
    finally:
        await drop_table(owner_conn, table)


async def test_two_fields_in_one_transaction_form_one_change_set(
    owner_conn: AppConnection, app_conn: AppConnection
) -> None:
    org = await create_org(owner_conn, "Exempel AB")
    user = await create_user(owner_conn)

    async with acting(app_conn, org, user_id=user, source="ui", request_id="req-42") as conn:
        await conn.execute(
            "update organizations set name = 'Örebro Förening' where id = %s", (org,)
        )
        await conn.execute("update organizations set accent_color = 'teal' where id = %s", (org,))

    rows = await events(owner_conn, org, org, action="updated")
    # One transaction shares occurred_at, so compare without order.
    assert sorted((r["field"], r["old_value"], r["new_value"]) for r in rows) == [
        ("accent_color", "slate", "teal"),
        ("name", "Exempel AB", "Örebro Förening"),
    ]
    assert len({r["tx_id"] for r in rows}) == 1
    assert {
        (r["entity_type"], r["actor_type"], r["actor_user_id"], r["source"], r["request_id"])
        for r in rows
    } == {("organization", "user", user, "ui", "req-42")}
    # The Swedish text round-trips through jsonb unchanged.
    [name] = [r for r in rows if r["field"] == "name"]
    assert json.loads(json.dumps(name["new_value"], ensure_ascii=False)) == "Örebro Förening"


async def test_insert_writes_a_created_snapshot_without_excluded_columns(
    owner_conn: AppConnection, app_conn: AppConnection, tracked_table: str
) -> None:
    org = await create_org(owner_conn)
    async with acting(app_conn, org, actor_type="import", source="import") as conn:
        cur = await conn.execute(
            sql.SQL(
                "insert into {} (organization_id, name) values (%s, 'Ny rad') returning id"
            ).format(sql.Identifier(tracked_table)),
            (org,),
        )
        row = await cur.fetchone()
    assert row is not None

    [created] = await events(owner_conn, org, row["id"])
    assert created["action"] == "created"
    assert created["field"] is None
    assert created["new_value"]["name"] == "Ny rad"
    assert "updated_at" not in created["new_value"]
    assert "updated_by_user_id" not in created["new_value"]
    assert (created["actor_type"], created["source"]) == ("import", "import")


async def test_no_op_and_excluded_updates_write_nothing(
    owner_conn: AppConnection, app_conn: AppConnection
) -> None:
    org = await create_org(owner_conn, "Oförändrad AB")
    user = await create_user(owner_conn)

    async with acting(app_conn, org, user_id=user) as conn:
        await conn.execute("update organizations set name = name where id = %s", (org,))
        await conn.execute(
            "update organizations set updated_by_user_id = %s where id = %s", (user, org)
        )

    assert await events(owner_conn, org, org, action="updated") == []


async def test_soft_delete_and_restore_are_single_events(
    owner_conn: AppConnection, app_conn: AppConnection, tracked_table: str
) -> None:
    org = await create_org(owner_conn)
    table = sql.Identifier(tracked_table)
    async with acting(app_conn, org) as conn:
        cur = await conn.execute(
            sql.SQL(
                "insert into {} (organization_id, name) values (%s, 'Rad') returning id"
            ).format(table),
            (org,),
        )
        row = await cur.fetchone()
    assert row is not None
    item = row["id"]

    async with acting(app_conn, org) as conn:
        await conn.execute(
            sql.SQL("update {} set deleted_at = now() where id = %s").format(table), (item,)
        )
    async with acting(app_conn, org) as conn:
        await conn.execute(
            sql.SQL("update {} set deleted_at = null, name = 'Återställd' where id = %s").format(
                table
            ),
            (item,),
        )

    rows = await events(owner_conn, org, item)
    assert [(r["action"], r["field"]) for r in rows[:2]] == [("created", None), ("deleted", None)]
    # Restore and the rename happened in one statement: same change set, any order.
    assert sorted((r["action"], r["field"] or "") for r in rows[2:]) == [
        ("restored", ""),
        ("updated", "name"),
    ]
    assert rows[2]["tx_id"] == rows[3]["tx_id"]


async def test_settings_are_diffed_per_top_level_key(
    owner_conn: AppConnection, app_conn: AppConnection
) -> None:
    org = await create_org(owner_conn)
    async with acting(app_conn, org) as conn:
        await conn.execute(
            "update organizations set settings = %s where id = %s",
            (json.dumps({"followUp": {"days": 3, "max": 4}, "theme": "ljus"}), org),
        )
    async with acting(app_conn, org) as conn:
        await conn.execute(
            "update organizations"
            " set settings = jsonb_set(settings, '{followUp,days}', '5') where id = %s",
            (org,),
        )

    rows = await events(owner_conn, org, org, action="updated")
    assert sorted(r["field"] for r in rows[:2]) == ["settings.followUp", "settings.theme"]
    last = rows[-1]
    assert last["field"] == "settings.followUp"
    assert last["old_value"] == {"days": 3, "max": 4}
    assert last["new_value"] == {"days": 5, "max": 4}
    assert len(rows) == 3


async def test_large_values_are_stored_as_a_hash(
    owner_conn: AppConnection, app_conn: AppConnection
) -> None:
    org = await create_org(owner_conn)
    big = {"notes": "å" * 70_000}
    async with acting(app_conn, org) as conn:
        await conn.execute(
            "update organizations set settings = %s where id = %s", (json.dumps(big), org)
        )

    [row] = await events(owner_conn, org, org, action="updated")
    assert row["field"] == "settings.notes"
    assert row["new_value"]["truncated"] is True
    assert len(row["new_value"]["sha256"]) == 64


async def test_a_write_without_actor_type_fails(
    owner_conn: AppConnection, app_conn: AppConnection
) -> None:
    org = await create_org(owner_conn)

    with pytest.raises(errors.InsufficientPrivilege, match=r"app\.actor_type is not set"):
        async with app_conn.transaction():
            await app_conn.execute("select set_config('app.org_id', %s, true)", (str(org),))
            await app_conn.execute(
                "update organizations set name = 'Utan aktör' where id = %s", (org,)
            )

    # A migration backfill without an actor fails the same way.
    with pytest.raises(errors.InsufficientPrivilege, match=r"app\.actor_type is not set"):
        async with owner_conn.transaction():
            await owner_conn.execute("select set_config('app.org_id', %s, true)", (str(org),))
            await owner_conn.execute(
                "update organizations set name = 'Utan aktör' where id = %s", (org,)
            )


async def test_membership_role_changes_are_recorded(
    owner_conn: AppConnection, app_conn: AppConnection
) -> None:
    org = await create_org(owner_conn)
    admin, member = await create_user(owner_conn), await create_user(owner_conn)
    await add_member(owner_conn, org, member, role="member")

    async with acting(app_conn, org, user_id=admin) as conn:
        await conn.execute(
            "update memberships set role = 'admin' where organization_id = %s and user_id = %s",
            (org, member),
        )
        # Activity is not history.
        await conn.execute(
            "update memberships set last_seen_at = now() where organization_id = %s", (org,)
        )

    async with in_context(owner_conn, org_id=org):
        cur = await owner_conn.execute(
            "select id from memberships where organization_id = %s and user_id = %s",
            (org, member),
        )
        membership = await cur.fetchone()
    assert membership is not None
    rows = await events(owner_conn, org, membership["id"])
    assert [(r["action"], r["field"], r["old_value"], r["new_value"]) for r in rows[1:]] == [
        ("updated", "role", "member", "admin")
    ]
    assert rows[0]["action"] == "created"
    assert rows[1]["actor_user_id"] == admin


async def test_history_is_isolated_per_organization(
    owner_conn: AppConnection, app_conn: AppConnection
) -> None:
    a = await create_org(owner_conn, "Org A")
    b = await create_org(owner_conn, "Org B")
    async with acting(app_conn, b) as conn:
        await conn.execute("update organizations set name = 'Hemlig B' where id = %s", (b,))

    async with acting(app_conn, a) as conn:
        cur = await conn.execute("select organization_id from record_events")
        seen = {row["organization_id"] for row in await cur.fetchall()}

    assert seen == {a}


async def test_history_cannot_be_written_into_another_organization(
    owner_conn: AppConnection, app_conn: AppConnection
) -> None:
    a, b = await create_org(owner_conn), await create_org(owner_conn)

    with pytest.raises(errors.InsufficientPrivilege, match="row-level security"):
        async with acting(app_conn, a) as conn:
            await conn.execute(
                "insert into record_events (organization_id, entity_type, entity_id, action,"
                " actor_type, source, tx_id) values (%s, 'organization', %s, 'updated',"
                " 'user', 'ui', txid_current())",
                (b, b),
            )


async def test_registered_fields_are_real_columns(owner_conn: AppConnection) -> None:
    for entity in REGISTRY:
        cur = await owner_conn.execute(
            "select column_name from information_schema.columns where table_name = %s",
            (entity.table,),
        )
        columns = {row["column_name"] for row in await cur.fetchall()}
        # Computed list fields (#38) are SQL expressions, not columns.
        stored = {name for name, spec in entity.fields.items() if not spec.computed}
        assert stored <= columns, entity.entity_type
        for ref in entity.parent_refs:
            assert ref.column in columns
            assert ref.entity_type in REGISTRY
