"""No silent hard deletes on tracked tables, and append-only record_events (#18)."""

import uuid
from collections.abc import AsyncIterator

import pytest
from psycopg import errors, sql

from .conftest import AppConnection
from .tenancy import create_from_template, create_org, drop_table, in_context

pytestmark = pytest.mark.integration


@pytest.fixture
async def tracked(
    owner_conn: AppConnection, app_conn: AppConnection
) -> AsyncIterator[tuple[str, uuid.UUID]]:
    """A tracked template table with one row, and its organization."""
    table = f"del_{uuid.uuid4().hex[:8]}"
    await create_from_template(owner_conn, table)
    await owner_conn.execute("select crm_track_history(%s::regclass, 'example_item')", (table,))
    org = await create_org(owner_conn)
    async with in_context(app_conn, org_id=org):
        await app_conn.execute(
            sql.SQL("insert into {} (organization_id, name) values (%s, 'Rad')").format(
                sql.Identifier(table)
            ),
            (org,),
        )
    try:
        yield table, org
    finally:
        await drop_table(owner_conn, table)


def _delete(table: str) -> sql.Composed:
    return sql.SQL("delete from {}").format(sql.Identifier(table))


async def test_app_cannot_delete_from_a_tracked_table(
    app_conn: AppConnection, tracked: tuple[str, uuid.UUID]
) -> None:
    table, org = tracked

    for erasure in ("off", "on"):
        with pytest.raises(errors.InsufficientPrivilege):
            async with in_context(app_conn, org_id=org):
                await app_conn.execute("select set_config('crm.erasure', %s, true)", (erasure,))
                await app_conn.execute(_delete(table))


async def test_owner_delete_is_blocked_without_the_erasure_flag(
    owner_conn: AppConnection, tracked: tuple[str, uuid.UUID]
) -> None:
    table, org = tracked

    with pytest.raises(errors.InsufficientPrivilege, match="hard delete not allowed"):
        async with in_context(owner_conn, org_id=org):
            await owner_conn.execute(_delete(table))


async def test_owner_with_the_erasure_flag_may_delete(
    owner_conn: AppConnection, tracked: tuple[str, uuid.UUID]
) -> None:
    # What the audited erasure function (#19), owned by crm_owner, will do.
    table, org = tracked

    async with in_context(owner_conn, org_id=org):
        await owner_conn.execute("select set_config('crm.erasure', 'on', true)")
        cur = await owner_conn.execute(_delete(table))
        assert cur.rowcount == 1


async def test_app_role_has_no_delete_on_core_tracked_tables(owner_conn: AppConnection) -> None:
    cur = await owner_conn.execute(
        "select has_table_privilege('crm_app', 'organizations', 'delete') as o,"
        " has_table_privilege('crm_app', 'memberships', 'delete') as m"
    )

    assert await cur.fetchone() == {"o": False, "m": False}


@pytest.mark.parametrize(
    "statement",
    [
        "update record_events set source = 'x'",
        "delete from record_events",
        "truncate record_events",
    ],
)
async def test_app_cannot_change_history(
    app_conn: AppConnection, tracked: tuple[str, uuid.UUID], statement: str
) -> None:
    _, org = tracked

    for redaction in ("off", "on"):
        with pytest.raises(errors.InsufficientPrivilege):
            async with in_context(app_conn, org_id=org):
                await app_conn.execute("select set_config('crm.redaction', %s, true)", (redaction,))
                await app_conn.execute(statement)


async def test_owner_changes_history_only_with_the_redaction_flag(
    owner_conn: AppConnection, tracked: tuple[str, uuid.UUID]
) -> None:
    _, org = tracked

    with pytest.raises(errors.InsufficientPrivilege, match="append-only"):
        async with in_context(owner_conn, org_id=org):
            await owner_conn.execute("update record_events set source = 'redigerad'")

    # What the redaction function (#19), owned by crm_owner, will do.
    async with in_context(owner_conn, org_id=org):
        await owner_conn.execute("select set_config('crm.redaction', 'on', true)")
        cur = await owner_conn.execute("update record_events set new_value = null")
        assert cur.rowcount >= 1
