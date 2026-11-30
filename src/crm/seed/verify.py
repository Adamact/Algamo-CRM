"""`verify_cross_org()`: no row may reference a row of another organization (R3).

For every foreign key between two tables that both have `organization_id`, count child
rows whose parent has a different `organization_id`. Tables are found through the catalog,
so epics adding tables need no change here.

Org-scoped tables use FORCE row-level security, which also binds the owner role the seed
runs as. So the check runs once without an organization (tables without RLS) and once per
organization: under RLS a parent in another organization is invisible, so "no parent with
the same key and the same organization" is exactly the cross-org case.
"""

from dataclasses import dataclass

import psycopg
from psycopg import sql
from psycopg.rows import DictRow

Connection = psycopg.AsyncConnection[DictRow]


@dataclass(frozen=True)
class OrgForeignKey:
    name: str
    table: str
    columns: tuple[str, ...]
    ref_table: str
    ref_columns: tuple[str, ...]


async def org_foreign_keys(conn: Connection) -> list[OrgForeignKey]:
    cur = await conn.execute(
        """
        select con.conname as name,
               child.relname as table,
               array(select a.attname from unnest(con.conkey) with ordinality k(n, i)
                     join pg_attribute a on a.attrelid = con.conrelid and a.attnum = k.n
                     order by k.i)::text[] as columns,
               parent.relname as ref_table,
               array(select a.attname from unnest(con.confkey) with ordinality k(n, i)
                     join pg_attribute a on a.attrelid = con.confrelid and a.attnum = k.n
                     order by k.i)::text[] as ref_columns
        from pg_constraint con
        join pg_class child on child.oid = con.conrelid
        join pg_class parent on parent.oid = con.confrelid
        where con.contype = 'f'
          and child.relnamespace = 'public'::regnamespace
          and parent.relnamespace = 'public'::regnamespace
          and exists (select 1 from pg_attribute a where a.attrelid = con.conrelid
                      and a.attname = 'organization_id' and not a.attisdropped)
          and exists (select 1 from pg_attribute a where a.attrelid = con.confrelid
                      and a.attname = 'organization_id' and not a.attisdropped)
        order by child.relname, con.conname
        """
    )
    return [
        OrgForeignKey(
            name=row["name"],
            table=row["table"],
            columns=tuple(row["columns"]),
            ref_table=row["ref_table"],
            ref_columns=tuple(row["ref_columns"]),
        )
        for row in await cur.fetchall()
    ]


def _mismatch_query(fk: OrgForeignKey) -> sql.Composed:
    join = sql.SQL(" and ").join(
        sql.SQL("p.{} = c.{}").format(sql.Identifier(ref), sql.Identifier(col))
        for col, ref in zip(fk.columns, fk.ref_columns, strict=True)
    )
    not_null = sql.SQL(" and ").join(
        sql.SQL("c.{} is not null").format(sql.Identifier(col)) for col in fk.columns
    )
    return sql.SQL(
        "select count(*) as n from {child} c where {not_null} and not exists "
        "(select 1 from {parent} p where {join} and p.organization_id = c.organization_id)"
    ).format(
        child=sql.Identifier(fk.table),
        parent=sql.Identifier(fk.ref_table),
        not_null=not_null,
        join=join,
    )


async def verify_cross_org(conn: Connection) -> dict[str, int]:
    """`{"table.constraint": rows}` for every foreign key with cross-org rows; empty if none.
    Must run inside a transaction (it sets `app.org_id` locally)."""
    fks = await org_foreign_keys(conn)
    if not fks:
        return {}
    cur = await conn.execute("select to_regclass('public.organizations') is not null as ok")
    row = await cur.fetchone()
    org_ids: list[str] = [""]
    if row and row["ok"]:
        cur = await conn.execute("select id from organizations order by id")
        org_ids += [str(r["id"]) for r in await cur.fetchall()]

    found: dict[str, int] = {}
    for org_id in org_ids:
        await conn.execute("select set_config('app.org_id', %s, true)", (org_id,))
        for fk in fks:
            cur = await conn.execute(_mismatch_query(fk))
            counted = await cur.fetchone()
            count = int(counted["n"]) if counted else 0
            if count:
                key = f"{fk.table}.{fk.name}"
                found[key] = max(found.get(key, 0), count)
    await conn.execute("select set_config('app.org_id', '', true)")
    return found
