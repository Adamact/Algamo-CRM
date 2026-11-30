"""Schema introspection for the isolation suite: every org-scoped table follows R3/R4.

`table_violations()` returns human-readable problems naming the table and the missing
piece; the tests assert there are none (after the allowlist), and the negative control
asserts that a deliberately broken table is reported.
"""

from dataclasses import dataclass

import psycopg
from psycopg.rows import DictRow

Connection = psycopg.AsyncConnection[DictRow]

APP_ROLE = "crm_app"

CHECKS = (
    "organization_id",  # organization_id uuid NOT NULL
    "organization_fk",  # FK organization_id -> organizations
    "organization_index",  # an index whose first column is organization_id
    "deleted_at",  # soft delete (R4)
    "history_trigger",  # crm_track_changes (R4)
    "hard_delete_trigger",  # crm_block_hard_delete (R4)
    "rls",  # ENABLE + FORCE row level security (R3)
    "app_policy",  # a policy that applies to crm_app
    "no_delete",  # crm_app has no DELETE privilege
)


@dataclass(frozen=True)
class Violation:
    table: str
    check: str
    message: str

    def __str__(self) -> str:
        return f"{self.table}: {self.message} [{self.check}]"


async def org_scoped_tables(conn: Connection, schema: str, global_tables: set[str]) -> list[str]:
    cur = await conn.execute(
        """
        select c.relname as table
        from pg_class c join pg_namespace n on n.oid = c.relnamespace
        where n.nspname = %s and c.relkind in ('r', 'p') and not c.relispartition
        order by c.relname
        """,
        (schema,),
    )
    return [row["table"] for row in await cur.fetchall() if row["table"] not in global_tables]


async def table_violations(conn: Connection, schema: str, table: str) -> list[Violation]:
    cur = await conn.execute(
        """
        with t as (
            select c.oid, c.relrowsecurity, c.relforcerowsecurity
            from pg_class c join pg_namespace n on n.oid = c.relnamespace
            where n.nspname = %(schema)s and c.relname = %(table)s
        ),
        org_col as (
            select a.attnum, format_type(a.atttypid, a.atttypmod) as type, a.attnotnull
            from pg_attribute a, t
            where a.attrelid = t.oid and a.attname = 'organization_id' and not a.attisdropped
        )
        select
            (select row_to_json(org_col) from org_col) as org_col,
            exists (
                select 1 from pg_constraint con, t, org_col
                where con.conrelid = t.oid and con.contype = 'f'
                  and con.conkey[1] = org_col.attnum
                  and con.confrelid = 'public.organizations'::regclass
            ) as org_fk,
            exists (
                select 1 from pg_index i, t, org_col
                where i.indrelid = t.oid and i.indkey[0] = org_col.attnum
            ) as org_index,
            exists (
                select 1 from pg_attribute a, t
                where a.attrelid = t.oid and a.attname = 'deleted_at' and not a.attisdropped
            ) as deleted_at,
            exists (
                select 1 from pg_trigger tg join pg_proc p on p.oid = tg.tgfoid, t
                where tg.tgrelid = t.oid and p.proname = 'crm_track_changes'
            ) as history_trigger,
            exists (
                select 1 from pg_trigger tg join pg_proc p on p.oid = tg.tgfoid, t
                where tg.tgrelid = t.oid and p.proname = 'crm_block_hard_delete'
            ) as hard_delete_trigger,
            (select relrowsecurity and relforcerowsecurity from t) as rls,
            exists (
                select 1 from pg_policies pol
                where pol.schemaname = %(schema)s and pol.tablename = %(table)s
                  and (pol.roles && array['public', %(app)s]::name[])
            ) as app_policy,
            (select has_table_privilege(%(app)s, t.oid, 'DELETE') from t) as app_delete
        """,
        {"schema": schema, "table": table, "app": APP_ROLE},
    )
    row = await cur.fetchone()
    assert row is not None
    found: list[Violation] = []

    def fail(check: str, message: str) -> None:
        found.append(Violation(table, check, message))

    org_col = row["org_col"]
    if org_col is None:
        fail("organization_id", "has no organization_id column")
    elif org_col["type"] != "uuid" or not org_col["attnotnull"]:
        fail("organization_id", f"organization_id must be uuid NOT NULL, is {org_col['type']}")
    if org_col is not None and not row["org_fk"]:
        fail("organization_fk", "organization_id has no foreign key to organizations")
    if org_col is not None and not row["org_index"]:
        fail("organization_index", "has no index starting with organization_id")
    if not row["deleted_at"]:
        fail("deleted_at", "has no deleted_at column (soft delete, R4)")
    if not row["history_trigger"]:
        fail("history_trigger", "has no crm_track_changes trigger (field history, R4)")
    if not row["hard_delete_trigger"]:
        fail("hard_delete_trigger", "has no crm_block_hard_delete trigger (R4)")
    if not row["rls"]:
        fail("rls", "does not ENABLE and FORCE row level security (R3)")
    if not row["app_policy"]:
        fail("app_policy", f"has no row-level security policy that applies to {APP_ROLE}")
    if row["app_delete"]:
        fail("no_delete", f"{APP_ROLE} has DELETE (business data is soft-deleted, R4)")
    return found


async def global_violations(conn: Connection) -> list[str]:
    """Role and function rules that hold for the whole schema."""
    problems: list[str] = []
    cur = await conn.execute(
        "select rolsuper, rolbypassrls from pg_roles where rolname = %s", (APP_ROLE,)
    )
    role = await cur.fetchone()
    if role is None or role["rolsuper"] or role["rolbypassrls"]:
        problems.append(f"{APP_ROLE} must exist without SUPERUSER and BYPASSRLS")
    cur = await conn.execute(
        """
        select c.relname from pg_class c join pg_roles r on r.oid = c.relowner
        where r.rolname = %s
        """,
        (APP_ROLE,),
    )
    for row in await cur.fetchall():
        problems.append(f"{APP_ROLE} owns {row['relname']}")
    cur = await conn.execute(
        """
        select p.oid::regprocedure::text as fn, p.proconfig,
               has_function_privilege('public', p.oid, 'execute') as public_exec
        from pg_proc p join pg_namespace n on n.oid = p.pronamespace
        where n.nspname = 'public' and p.prosecdef
        """
    )
    for fn in await cur.fetchall():
        if not any(c.startswith("search_path=") for c in fn["proconfig"] or []):
            problems.append(f"SECURITY DEFINER {fn['fn']} does not set search_path")
        if fn["public_exec"]:
            problems.append(f"SECURITY DEFINER {fn['fn']} is executable by PUBLIC")
    return problems
