"""Tags (#35) and the junction pattern that links them to records.

A junction table (`company_tags`, `person_tags`, …) has the standard columns, composite
foreign keys to both sides and a partial unique index on the pair:

    create table company_tags (
        id uuid primary key default gen_random_uuid(),
        organization_id uuid not null references organizations (id) on delete restrict,
        company_id uuid not null, tag_id uuid not null,
        ...standard audit and soft-delete columns...,
        foreign key (organization_id, company_id) references companies (organization_id, id),
        foreign key (organization_id, tag_id) references tags (organization_id, id)
    );
    create unique index company_tags_pair_key on company_tags
        (organization_id, company_id, tag_id) where deleted_at is null;

Removing a tag soft-deletes the link row and adding it again restores that row, so nothing
is hard-deleted and the parent's history shows both (crm.kunder.timeline_children).
"""

from typing import Any
from uuid import UUID

from psycopg import sql

from crm.core.errors import ApiError
from crm.tenant.context import OrgContext
from crm.tenant.tx import Connection

MAX_NAME = 60


async def list_tags(conn: Connection, ctx: OrgContext) -> list[dict[str, Any]]:
    cur = await conn.execute(
        "select id, name, color from tags where organization_id = %s and deleted_at is null"
        " order by name",
        (ctx.org.id,),
    )
    return [dict(row) for row in await cur.fetchall()]


async def create_tag(
    conn: Connection, ctx: OrgContext, name: str, color: str | None = None
) -> tuple[dict[str, Any], bool]:
    """The tag named `name` (case-insensitive), created if missing; `(tag, created)`."""
    name = " ".join(name.split())
    if not name or len(name) > MAX_NAME:
        raise ApiError(422, "invalid_tag_name")
    cur = await conn.execute(
        """
        insert into tags (organization_id, name, color, created_by_user_id, updated_by_user_id)
        values (%s, %s, %s, %s, %s)
        on conflict (organization_id, lower(name)) where deleted_at is null do nothing
        returning id, name, color
        """,
        (ctx.org.id, name, color, ctx.user.id, ctx.user.id),
    )
    row = await cur.fetchone()
    if row is not None:
        return dict(row), True
    cur = await conn.execute(
        "select id, name, color from tags where organization_id = %s and lower(name) = lower(%s)"
        " and deleted_at is null",
        (ctx.org.id, name),
    )
    existing = await cur.fetchone()
    assert existing is not None  # noqa: S101 - the insert conflicted with this row
    return dict(existing), False


async def set_link(
    conn: Connection,
    ctx: OrgContext,
    table: str,
    parent_column: str,
    parent_id: UUID,
    tag_id: UUID,
    *,
    present: bool,
) -> bool:
    """Add (`present=True`) or remove a tag link in a junction table; True if it changed.

    Adding restores the most recent removed link row before inserting a new one.
    """
    names = {"table": sql.Identifier(table), "parent": sql.Identifier(parent_column)}
    if not present:
        cur = await conn.execute(
            sql.SQL(
                "update {table} set deleted_at = now(), deleted_by_user_id = %s,"
                " updated_by_user_id = %s"
                " where organization_id = %s and {parent} = %s and tag_id = %s"
                " and deleted_at is null"
            ).format(**names),
            (ctx.user.id, ctx.user.id, ctx.org.id, parent_id, tag_id),
        )
        return cur.rowcount > 0
    cur = await conn.execute(
        sql.SQL(
            "select 1 from {table} where organization_id = %s and {parent} = %s and tag_id = %s"
            " and deleted_at is null"
        ).format(**names),
        (ctx.org.id, parent_id, tag_id),
    )
    if await cur.fetchone() is not None:
        return False
    cur = await conn.execute(
        sql.SQL(
            "update {table} set deleted_at = null, deleted_by_user_id = null,"
            " updated_by_user_id = %s"
            " where id = (select id from {table} where organization_id = %s and {parent} = %s"
            " and tag_id = %s and deleted_at is not null order by deleted_at desc limit 1)"
        ).format(**names),
        (ctx.user.id, ctx.org.id, parent_id, tag_id),
    )
    if cur.rowcount:
        return True
    await conn.execute(
        sql.SQL(
            "insert into {table} (organization_id, {parent}, tag_id, created_by_user_id,"
            " updated_by_user_id) values (%s, %s, %s, %s, %s)"
        ).format(**names),
        (ctx.org.id, parent_id, tag_id, ctx.user.id, ctx.user.id),
    )
    return True
