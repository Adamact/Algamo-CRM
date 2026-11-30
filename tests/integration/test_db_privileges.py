"""The database privilege model (#106), proven against a real Postgres with
deploy/postgres/hardening.sql applied to this worker's database.

The file's connection limits and crm_app timeouts are left out here: they are cluster-wide
and the test harness itself opens many crm_owner connections in parallel. Their values are
asserted on the file (tests/unit/test_ops_isolation.py) and checked on the server with
`crm ops-check-isolation`.
"""

import re
import uuid
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import psycopg
import pytest
from psycopg import errors, sql
from psycopg.rows import dict_row

from .conftest import ADMIN_URL, APP_URL, AppConnection, HarnessDatabase, url_for
from .tenancy import add_member, create_org, create_user, in_context

pytestmark = pytest.mark.integration

HARDENING = Path(__file__).resolve().parents[2] / "deploy" / "postgres" / "hardening.sql"
_CLUSTER_WIDE = re.compile(
    r"^ALTER ROLE \w+ (CONNECTION LIMIT|SET (statement_timeout|idle_in_transaction|lock_timeout))",
    re.M,
)


def hardening_for_tests() -> str:
    text = HARDENING.read_text(encoding="utf-8")
    return "\n".join(line for line in text.splitlines() if not _CLUSTER_WIDE.match(line))


# Roles are cluster objects: xdist workers apply the file one at a time (CREATE ROLE and
# ALTER ROLE race otherwise). Advisory locks are per database, so take it in `postgres`.
HARDENING_LOCK_KEY = 0x63726D5F68617264  # "crm_hard"


@pytest.fixture
async def superuser(test_database: HarnessDatabase) -> AsyncIterator[AppConnection]:
    """A superuser connection to this worker's database, with hardening.sql applied."""
    async with (
        await psycopg.AsyncConnection.connect(ADMIN_URL, autocommit=True) as lock_conn,
        await psycopg.AsyncConnection.connect(
            url_for(ADMIN_URL, test_database.name), autocommit=True, row_factory=dict_row
        ) as conn,
    ):
        await lock_conn.execute("select pg_advisory_lock(%s)", (HARDENING_LOCK_KEY,))
        try:
            await conn.execute(hardening_for_tests().encode())
        finally:
            await lock_conn.execute("select pg_advisory_unlock(%s)", (HARDENING_LOCK_KEY,))
        yield conn


async def _as(conn: AppConnection, role: str, query: str, params: tuple = ()) -> list[dict]:  # type: ignore[type-arg]
    """Run `query` as `role` (SET ROLE: its privileges, RLS and BYPASSRLS apply)."""
    async with conn.transaction():
        await conn.execute(sql.SQL("set local role {}").format(sql.Identifier(role)))
        cur = await conn.execute(query.encode(), params)
        return await cur.fetchall() if cur.description else []


async def test_app_role_is_unprivileged(superuser: AppConnection) -> None:
    cur = await superuser.execute(
        "select rolsuper, rolbypassrls, rolcreaterole, rolcreatedb from pg_roles"
        " where rolname = 'crm_app'"
    )
    assert await cur.fetchone() == {
        "rolsuper": False,
        "rolbypassrls": False,
        "rolcreaterole": False,
        "rolcreatedb": False,
    }
    cur = await superuser.execute(
        "select count(*) as n from pg_class c join pg_roles r on r.oid = c.relowner"
        " where r.rolname = 'crm_app'"
    )
    assert await cur.fetchone() == {"n": 0}


@pytest.mark.parametrize(
    "statement",
    [
        "create table app_made (id int)",
        "drop table memberships",
        "truncate memberships",
        "alter table memberships add column x int",
        "update audit_log set action = 'x'",
        "delete from audit_log",
        "update record_events set field = 'x'",
        "delete from record_events",
    ],
)
async def test_app_role_cannot_change_schema_or_history(
    app_conn: AppConnection, statement: str
) -> None:
    with pytest.raises((errors.InsufficientPrivilege, errors.RaiseException)):
        async with app_conn.transaction():
            await app_conn.execute(statement.encode())


async def test_app_role_sees_nothing_without_an_organization(
    app_conn: AppConnection, owner_conn: AppConnection
) -> None:
    org = await create_org(owner_conn)
    await add_member(owner_conn, org, await create_user(owner_conn))
    async with in_context(app_conn):
        for table in ("memberships", "record_events", "audit_log"):
            cur = await app_conn.execute(
                sql.SQL("select count(*) as n from {}").format(sql.Identifier(table))
            )
            assert await cur.fetchone() == {"n": 0}, table


async def test_readonly_reads_one_organization_and_cannot_write(
    superuser: AppConnection, owner_conn: AppConnection
) -> None:
    org_a, org_b = await create_org(owner_conn), await create_org(owner_conn)
    for org in (org_a, org_b):
        await add_member(owner_conn, org, await create_user(owner_conn))

    async with superuser.transaction():
        await superuser.execute("set local role crm_readonly")
        await superuser.execute("select set_config('app.org_id', %s, true)", (str(org_a),))
        cur = await superuser.execute("select distinct organization_id from memberships")
        assert [r["organization_id"] for r in await cur.fetchall()] == [org_a]

    for statement in (
        "insert into audit_log (action) values ('x')",
        "update memberships set title = 'x'",
        "delete from memberships",
    ):
        with pytest.raises(errors.InsufficientPrivilege):
            await _as(superuser, "crm_readonly", statement)


async def test_backup_reads_every_organization_and_cannot_write(
    superuser: AppConnection, owner_conn: AppConnection
) -> None:
    orgs = {await create_org(owner_conn) for _ in range(2)}
    for org in orgs:
        await add_member(owner_conn, org, await create_user(owner_conn))

    rows = await _as(superuser, "crm_backup", "select distinct organization_id from memberships")
    assert orgs <= {r["organization_id"] for r in rows}
    with pytest.raises(errors.InsufficientPrivilege):
        await _as(superuser, "crm_backup", "update memberships set title = 'x'")
    cur = await superuser.execute(
        "select pg_has_role('crm_backup', 'pg_read_all_data', 'MEMBER') as member,"
        " rolbypassrls from pg_roles where rolname = 'crm_backup'"
    )
    assert await cur.fetchone() == {"member": False, "rolbypassrls": True}


async def test_tables_created_later_are_readable_by_readonly_and_backup(
    superuser: AppConnection, owner_conn: AppConnection
) -> None:
    table = f"later_{uuid.uuid4().hex[:8]}"
    await owner_conn.execute(sql.SQL("create table {} (id int)").format(sql.Identifier(table)))
    try:
        await owner_conn.execute(sql.SQL("insert into {} values (1)").format(sql.Identifier(table)))
        for role in ("crm_readonly", "crm_backup"):
            rows = await _as(superuser, role, f"select id from {table}")  # noqa: S608
            assert rows == [{"id": 1}], role
    finally:
        await owner_conn.execute(sql.SQL("drop table {}").format(sql.Identifier(table)))


@pytest.fixture
def other_app_database(admin_conn: psycopg.Connection) -> Iterator[str]:  # type: ignore[type-arg]
    """A second database like the co-hosted app's, with CONNECT revoked from PUBLIC (the
    cluster checklist in docs/ops/isolation.md)."""
    name = f"other_app_{uuid.uuid4().hex[:8]}"
    admin_conn.execute(sql.SQL("create database {}").format(sql.Identifier(name)))
    admin_conn.execute(
        sql.SQL("revoke connect on database {} from public").format(sql.Identifier(name))
    )
    try:
        yield name
    finally:
        admin_conn.execute(sql.SQL("drop database {}").format(sql.Identifier(name)))


async def test_app_role_cannot_connect_to_another_database(other_app_database: str) -> None:
    with pytest.raises(psycopg.OperationalError, match="permission denied"):
        await psycopg.AsyncConnection.connect(url_for(APP_URL, other_app_database))


async def test_hardening_applies_before_migrations_and_twice(
    other_app_database: str,
) -> None:
    """provision.sh may run it on a database that migrations have not touched yet, and
    reruns it on every provision."""
    async with (
        await psycopg.AsyncConnection.connect(ADMIN_URL, autocommit=True) as lock_conn,
        await psycopg.AsyncConnection.connect(
            url_for(ADMIN_URL, other_app_database), autocommit=True
        ) as conn,
    ):
        await lock_conn.execute("select pg_advisory_lock(%s)", (HARDENING_LOCK_KEY,))
        try:
            for _ in range(2):
                await conn.execute(hardening_for_tests().encode())
        finally:
            await lock_conn.execute("select pg_advisory_unlock(%s)", (HARDENING_LOCK_KEY,))
