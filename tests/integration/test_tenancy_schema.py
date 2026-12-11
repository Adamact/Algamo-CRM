"""Catalog tests for the tenancy foundation: roles, privileges, the org-scoped table
template and the SECURITY DEFINER rules."""

import uuid
from collections.abc import AsyncIterator

import pytest
from psycopg import errors, sql

from .conftest import AppConnection
from .tenancy import create_from_template, drop_table

pytestmark = pytest.mark.integration


@pytest.fixture
async def template_table(owner_conn: AppConnection) -> AsyncIterator[str]:
    table = f"tpl_{uuid.uuid4().hex[:8]}"
    await create_from_template(owner_conn, table)
    try:
        yield table
    finally:
        await drop_table(owner_conn, table)


async def _one(conn: AppConnection, query: str, *params: object) -> dict[str, object]:
    cur = await conn.execute(query, params)  # type: ignore[arg-type]
    row = await cur.fetchone()
    assert row is not None
    return row


async def test_app_role_is_unprivileged_and_owns_nothing(owner_conn: AppConnection) -> None:
    role = await _one(
        owner_conn,
        "select rolsuper, rolbypassrls, rolcreaterole, rolcreatedb from pg_roles"
        " where rolname = 'crm_app'",
    )
    assert role == {
        "rolsuper": False,
        "rolbypassrls": False,
        "rolcreaterole": False,
        "rolcreatedb": False,
    }
    owned = await _one(
        owner_conn,
        "select (select count(*) from pg_class where relowner = 'crm_app'::regrole)"
        " + (select count(*) from pg_proc where proowner = 'crm_app'::regrole) as n",
    )
    assert owned["n"] == 0


async def test_app_role_cannot_create_in_public(app_conn: AppConnection) -> None:
    with pytest.raises(errors.InsufficientPrivilege):
        await app_conn.execute("create table app_may_not_create (id int)")


async def test_tables_created_later_grant_no_delete(
    owner_conn: AppConnection, app_conn: AppConnection
) -> None:
    table = f"later_{uuid.uuid4().hex[:8]}"
    await owner_conn.execute(sql.SQL("create table {} (id int)").format(sql.Identifier(table)))
    try:
        privileges = await _one(
            owner_conn,
            "select has_table_privilege('crm_app', %s, 'select') as s,"
            " has_table_privilege('crm_app', %s, 'insert') as i,"
            " has_table_privilege('crm_app', %s, 'update') as u,"
            " has_table_privilege('crm_app', %s, 'delete') as d",
            table,
            table,
            table,
            table,
        )
        assert privileges == {"s": True, "i": True, "u": True, "d": False}
        with pytest.raises(errors.InsufficientPrivilege):
            await app_conn.execute(sql.SQL("delete from {}").format(sql.Identifier(table)))
    finally:
        await drop_table(owner_conn, table)


@pytest.mark.parametrize("table", ["organizations", "memberships", "users", "user_sessions"])
async def test_no_delete_on_core_tables(owner_conn: AppConnection, table: str) -> None:
    row = await _one(owner_conn, "select has_table_privilege('crm_app', %s, 'delete') as d", table)

    assert row["d"] is False


async def test_functions_created_later_are_not_public(owner_conn: AppConnection) -> None:
    name = f"later_fn_{uuid.uuid4().hex[:8]}"
    await owner_conn.execute(
        sql.SQL("create function {}() returns int language sql as 'select 1'").format(
            sql.Identifier(name)
        )
    )
    try:
        row = await _one(
            owner_conn,
            "select has_function_privilege('crm_app', %s, 'execute') as x",
            f"{name}()",
        )
        assert row["x"] is False
    finally:
        await owner_conn.execute(sql.SQL("drop function {}()").format(sql.Identifier(name)))


async def test_rls_helpers_are_granted_but_enable_is_not(owner_conn: AppConnection) -> None:
    row = await _one(
        owner_conn,
        "select has_function_privilege('crm_app', 'crm_current_org_id()', 'execute') as org,"
        " has_function_privilege('crm_app', 'crm_current_user_id()', 'execute') as usr,"
        " has_function_privilege('crm_app', 'crm_slug_exists(text)', 'execute') as slug,"
        " has_function_privilege('crm_app', 'crm_enable_org_rls(regclass)', 'execute') as rls",
    )

    assert row == {"org": True, "usr": True, "slug": True, "rls": False}


async def test_every_security_definer_function_follows_the_rules(
    owner_conn: AppConnection,
) -> None:
    cur = await owner_conn.execute(
        """
        select p.oid::regprocedure::text as fn, p.proconfig,
               has_function_privilege('public', p.oid, 'execute') as public_exec,
               has_function_privilege('crm_app', p.oid, 'execute') as app_exec
        from pg_proc p join pg_namespace n on n.oid = p.pronamespace
        where n.nspname = 'public' and p.prosecdef
        """
    )
    definers = await cur.fetchall()

    assert definers, "expected at least crm_slug_exists(text)"
    for fn in definers:
        # A fixed search_path that starts with pg_catalog; pg_temp, if named, comes last.
        [path] = [c for c in fn["proconfig"] or [] if c.startswith("search_path=")]
        schemas = [s.strip() for s in path.removeprefix("search_path=").split(",")]
        assert schemas[0] == "pg_catalog", fn["fn"]
        assert "pg_temp" not in schemas[:-1], fn["fn"]
        assert fn["public_exec"] is False, fn["fn"]
        assert fn["app_exec"] is True, fn["fn"]


async def test_template_table_follows_the_convention(
    owner_conn: AppConnection, template_table: str
) -> None:
    rel = await _one(
        owner_conn,
        "select relrowsecurity, relforcerowsecurity from pg_class where oid = %s::regclass",
        template_table,
    )
    assert rel == {"relrowsecurity": True, "relforcerowsecurity": True}

    column = await _one(
        owner_conn,
        "select is_nullable, data_type from information_schema.columns"
        " where table_name = %s and column_name = 'organization_id'",
        template_table,
    )
    assert column == {"is_nullable": "NO", "data_type": "uuid"}

    cur = await owner_conn.execute(
        """
        select contype, confrelid::regclass::text as target,
               array(select a.attname::text from unnest(conkey) k
                     join pg_attribute a on a.attrelid = conrelid and a.attnum = k
                     order by k) as cols
        from pg_constraint where conrelid = %s::regclass
        """,
        (template_table,),
    )
    constraints = [(r["contype"], r["target"], r["cols"]) for r in await cur.fetchall()]
    assert ("f", "organizations", ["organization_id"]) in constraints
    assert ("u", "-", ["id", "organization_id"]) in [
        (c, t, sorted(cols)) for c, t, cols in constraints
    ]

    index = await _one(
        owner_conn,
        """
        select count(*) as n from pg_index i
        join pg_attribute a on a.attrelid = i.indrelid and a.attnum = i.indkey[0]
        where i.indrelid = %s::regclass and a.attname = 'organization_id'
          and not i.indisunique
        """,
        template_table,
    )
    assert index["n"] >= 1

    policy = await _one(
        owner_conn,
        "select cmd, qual, with_check from pg_policies where tablename = %s"
        " and policyname = 'org_isolation'",
        template_table,
    )
    assert policy["cmd"] == "ALL"
    assert "crm_current_org_id()" in str(policy["qual"])
    assert "crm_current_org_id()" in str(policy["with_check"])


async def test_enable_org_rls_is_idempotent(owner_conn: AppConnection, template_table: str) -> None:
    await owner_conn.execute("select crm_enable_org_rls(%s::regclass)", (template_table,))

    row = await _one(
        owner_conn,
        "select array_agg(policyname order by policyname) as names from pg_policies"
        " where tablename = %s",
        template_table,
    )
    # The isolation policy, and the offboarding purge's delete policy (#118).
    assert row["names"] == ["org_isolation", "org_purge"]


@pytest.mark.parametrize("table", ["organizations", "memberships"])
async def test_core_tables_force_rls(owner_conn: AppConnection, table: str) -> None:
    row = await _one(
        owner_conn,
        "select relrowsecurity, relforcerowsecurity from pg_class where oid = %s::regclass",
        table,
    )

    assert row == {"relrowsecurity": True, "relforcerowsecurity": True}
