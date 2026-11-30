"""Row-level security as crm_app: tenant isolation on a template table, composite foreign
keys, and the organizations/memberships policies."""

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass

import pytest
from psycopg import errors, sql

from crm.tenant.slug import unique_slug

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


@dataclass(frozen=True)
class Orgs:
    a: uuid.UUID
    b: uuid.UUID
    table: str


@pytest.fixture
async def orgs(owner_conn: AppConnection, app_conn: AppConnection) -> AsyncIterator[Orgs]:
    """Two organizations and a template table with one row in each."""
    table = f"items_{uuid.uuid4().hex[:8]}"
    await create_from_template(owner_conn, table)
    a = await create_org(owner_conn, "Exempel A AB")
    b = await create_org(owner_conn, "Exempel B AB")
    insert = sql.SQL("insert into {} (organization_id, name) values (%s, %s)").format(
        sql.Identifier(table)
    )
    for org, name in ((a, "Rad A"), (b, "Rad B")):
        async with in_context(app_conn, org_id=org):
            await app_conn.execute(insert, (org, name))
    try:
        yield Orgs(a, b, table)
    finally:
        await drop_table(owner_conn, table)


def _select_names(table: str) -> sql.Composed:
    return sql.SQL("select name from {} order by name").format(sql.Identifier(table))


async def _names(conn: AppConnection, table: str) -> list[str]:
    cur = await conn.execute(_select_names(table))
    return [row["name"] for row in await cur.fetchall()]


async def test_app_sees_only_the_current_organizations_rows(
    app_conn: AppConnection, orgs: Orgs
) -> None:
    async with in_context(app_conn, org_id=orgs.a):
        assert await _names(app_conn, orgs.table) == ["Rad A"]
    async with in_context(app_conn, org_id=orgs.b):
        assert await _names(app_conn, orgs.table) == ["Rad B"]


async def test_inserting_into_another_organization_fails(
    app_conn: AppConnection, orgs: Orgs
) -> None:
    with pytest.raises(errors.InsufficientPrivilege, match="row-level security"):
        async with in_context(app_conn, org_id=orgs.a):
            await app_conn.execute(
                sql.SQL("insert into {} (organization_id, name) values (%s, 'Smuggel')").format(
                    sql.Identifier(orgs.table)
                ),
                (orgs.b,),
            )


async def test_moving_a_row_to_another_organization_fails(
    app_conn: AppConnection, orgs: Orgs
) -> None:
    with pytest.raises(errors.InsufficientPrivilege, match="row-level security"):
        async with in_context(app_conn, org_id=orgs.a):
            await app_conn.execute(
                sql.SQL("update {} set organization_id = %s").format(sql.Identifier(orgs.table)),
                (orgs.b,),
            )


async def test_updates_cannot_reach_another_organizations_rows(
    app_conn: AppConnection, owner_conn: AppConnection, orgs: Orgs
) -> None:
    async with in_context(app_conn, org_id=orgs.a):
        cur = await app_conn.execute(
            sql.SQL("update {} set name = 'Ändrad' where organization_id = %s").format(
                sql.Identifier(orgs.table)
            ),
            (orgs.b,),
        )
        assert cur.rowcount == 0

    async with in_context(owner_conn, org_id=orgs.b):
        assert await _names(owner_conn, orgs.table) == ["Rad B"]


async def test_without_an_organization_nothing_is_visible_or_insertable(
    app_conn: AppConnection, orgs: Orgs
) -> None:
    async with in_context(app_conn):
        assert await _names(app_conn, orgs.table) == []
    # Not even inside a transaction: a plain autocommit statement.
    assert await _names(app_conn, orgs.table) == []

    with pytest.raises(errors.InsufficientPrivilege, match="row-level security"):
        await app_conn.execute(
            sql.SQL("insert into {} (organization_id, name) values (%s, 'Utan org')").format(
                sql.Identifier(orgs.table)
            ),
            (orgs.a,),
        )


async def test_the_owner_is_subject_to_the_policy_too(
    owner_conn: AppConnection, orgs: Orgs
) -> None:
    # FORCE ROW LEVEL SECURITY: a migration backfill must set app.org_id.
    assert await _names(owner_conn, orgs.table) == []
    async with in_context(owner_conn, org_id=orgs.a):
        assert await _names(owner_conn, orgs.table) == ["Rad A"]


async def test_setting_is_transaction_local(app_conn: AppConnection, orgs: Orgs) -> None:
    async with in_context(app_conn, org_id=orgs.a):
        pass

    assert await _names(app_conn, orgs.table) == []


async def test_composite_foreign_key_blocks_cross_org_children(
    owner_conn: AppConnection, app_conn: AppConnection, orgs: Orgs
) -> None:
    child = f"{orgs.table}_children"
    await owner_conn.execute(
        sql.SQL(
            """
            create table {child} (
                id uuid primary key default gen_random_uuid(),
                organization_id uuid not null references organizations (id),
                item_id uuid not null,
                foreign key (organization_id, item_id) references {parent} (organization_id, id)
            );
            select crm_enable_org_rls({child_literal});
            """
        ).format(
            child=sql.Identifier(child),
            parent=sql.Identifier(orgs.table),
            child_literal=sql.Literal(child),
        )
    )
    try:
        async with in_context(owner_conn, org_id=orgs.b):
            cur = await owner_conn.execute(
                sql.SQL("select id from {}").format(sql.Identifier(orgs.table))
            )
            row = await cur.fetchone()
            assert row is not None
            b_item = row["id"]

        insert = sql.SQL("insert into {} (organization_id, item_id) values (%s, %s)").format(
            sql.Identifier(child)
        )
        with pytest.raises(errors.ForeignKeyViolation):
            async with in_context(app_conn, org_id=orgs.a):
                await app_conn.execute(insert, (orgs.a, b_item))

        async with in_context(app_conn, org_id=orgs.b):
            await app_conn.execute(insert, (orgs.b, b_item))
    finally:
        await drop_table(owner_conn, child)


async def test_duplicate_membership_fails(owner_conn: AppConnection) -> None:
    org = await create_org(owner_conn)
    user = await create_user(owner_conn)
    await add_member(owner_conn, org, user)

    with pytest.raises(errors.UniqueViolation):
        await add_member(owner_conn, org, user, role="admin")


async def test_user_context_sees_own_organizations_and_memberships(
    owner_conn: AppConnection, app_conn: AppConnection
) -> None:
    mine_active = await create_org(owner_conn, "Min förening")
    mine_deactivated = await create_org(owner_conn, "Gammal förening")
    other = await create_org(owner_conn, "Någon annans AB")
    me = await create_user(owner_conn)
    colleague = await create_user(owner_conn)
    await add_member(owner_conn, mine_active, me, role="owner")
    await add_member(owner_conn, mine_deactivated, me, status="deactivated")
    await add_member(owner_conn, mine_active, colleague)
    await add_member(owner_conn, other, colleague)

    async with in_context(app_conn, user_id=me):
        cur = await app_conn.execute("select id from organizations")
        assert {row["id"] for row in await cur.fetchall()} == {mine_active, mine_deactivated}
        cur = await app_conn.execute("select organization_id, user_id from memberships")
        assert {(r["organization_id"], r["user_id"]) for r in await cur.fetchall()} == {
            (mine_active, me),
            (mine_deactivated, me),
        }


async def test_org_context_sees_the_organizations_memberships(
    owner_conn: AppConnection, app_conn: AppConnection
) -> None:
    org = await create_org(owner_conn)
    other = await create_org(owner_conn)
    alice, bob = await create_user(owner_conn), await create_user(owner_conn)
    await add_member(owner_conn, org, alice)
    await add_member(owner_conn, org, bob)
    await add_member(owner_conn, other, bob)

    async with in_context(app_conn, org_id=org):
        cur = await app_conn.execute("select user_id from memberships")
        assert {row["user_id"] for row in await cur.fetchall()} == {alice, bob}
        cur = await app_conn.execute("select id from organizations")
        assert [row["id"] for row in await cur.fetchall()] == [org]


async def test_memberships_are_written_only_in_the_current_organization(
    owner_conn: AppConnection, app_conn: AppConnection
) -> None:
    org, other = await create_org(owner_conn), await create_org(owner_conn)
    user = await create_user(owner_conn)

    with pytest.raises(errors.InsufficientPrivilege, match="row-level security"):
        async with in_context(app_conn, org_id=org):
            await app_conn.execute(
                "insert into memberships (organization_id, user_id, role)"
                " values (%s, %s, 'member')",
                (other, user),
            )

    async with in_context(app_conn, org_id=org):
        await app_conn.execute(
            "insert into memberships (organization_id, user_id, role) values (%s, %s, 'member')",
            (org, user),
        )


async def test_app_updates_only_the_current_organization_and_cannot_create_one(
    owner_conn: AppConnection, app_conn: AppConnection
) -> None:
    org, other = await create_org(owner_conn, "Före"), await create_org(owner_conn, "Annan")

    async with in_context(app_conn, org_id=org):
        cur = await app_conn.execute(
            "update organizations set name = 'Efter' where id = any(%s)", ([org, other],)
        )
        assert cur.rowcount == 1

    cur = await owner_conn.execute(
        "select id, name from organizations where id = any(%s)", ([org, other],)
    )
    assert {row["id"]: row["name"] for row in await cur.fetchall()} == {
        org: "Efter",
        other: "Annan",
    }

    with pytest.raises(errors.InsufficientPrivilege, match="row-level security"):
        async with in_context(app_conn, org_id=org):
            await app_conn.execute(
                "insert into organizations (name, slug) values ('Ny AB', 'ny-ab-test')"
            )


@pytest.mark.parametrize("table", ["organizations", "memberships"])
async def test_app_cannot_delete_core_rows(app_conn: AppConnection, table: str) -> None:
    with pytest.raises(errors.InsufficientPrivilege):
        await app_conn.execute(sql.SQL("delete from {}").format(sql.Identifier(table)))


async def test_unique_slug_sees_every_organization_through_rls(
    owner_conn: AppConnection, app_conn: AppConnection
) -> None:
    first = await unique_slug(app_conn, "Älgamo")
    await owner_conn.execute(
        "insert into organizations (name, slug) values ('Älgamo', %s)", (first,)
    )

    # crm_app cannot see that organization, yet the next slug is still distinct.
    second = await unique_slug(app_conn, "Algamo")
    await owner_conn.execute(
        "insert into organizations (name, slug) values ('Algamo', %s)", (second,)
    )

    assert (first, second) == ("algamo", "algamo-2")
    assert await unique_slug(app_conn, "ÄLGAMO") == "algamo-3"


async def test_slug_format_is_enforced_by_the_database(owner_conn: AppConnection) -> None:
    with pytest.raises(errors.CheckViolation):
        await owner_conn.execute(
            "insert into organizations (name, slug) values ('Älgamo', 'Älgamo')"
        )
