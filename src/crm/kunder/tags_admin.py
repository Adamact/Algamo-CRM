"""Tag management in Inställningar → Fält och taggar → Taggar (#46).

- Rename and recolor: the new name shows everywhere, no record changes. Names are unique
  per organization, case-insensitively (`tag_name_taken`).
- `Ta bort tagg` soft-deletes the tag and keeps its link rows: it disappears from chips and
  pickers, and restoring it from the Papperskorg brings it back on the same records.
- `Slå ihop med…` moves every link of tag A to tag B (a record that already has B loses
  only A) and soft-deletes A, in one transaction. Each record gets history rows through
  its link table.
"""

from typing import Any
from uuid import UUID

import psycopg
from psycopg import sql

from crm.core.errors import ApiError
from crm.kunder.tags import MAX_NAME, set_link
from crm.tenant.context import OrgContext
from crm.tenant.scoped import update_scoped
from crm.tenant.tx import Connection

# (link table, parent column, parent table)
JUNCTIONS: tuple[tuple[str, str, str], ...] = (
    ("company_tags", "company_id", "companies"),
    ("person_tags", "person_id", "people"),
)


async def usage(conn: Connection, ctx: OrgContext) -> dict[str, int]:
    """Live records per tag id (deleted records and removed links do not count)."""
    counts: dict[str, int] = {}
    for table, parent, parent_table in JUNCTIONS:
        cur = await conn.execute(
            sql.SQL(
                "select l.tag_id, count(*) as n from {table} l join {parents} p"
                " on p.id = l.{parent} and p.organization_id = l.organization_id"
                " where l.organization_id = %s and l.deleted_at is null"
                " and p.deleted_at is null group by l.tag_id"
            ).format(
                table=sql.Identifier(table),
                parents=sql.Identifier(parent_table),
                parent=sql.Identifier(parent),
            ),
            (ctx.org.id,),
        )
        for row in await cur.fetchall():
            key = str(row["tag_id"])
            counts[key] = counts.get(key, 0) + int(row["n"])
    return counts


async def _tag(conn: Connection, ctx: OrgContext, tag_id: UUID) -> dict[str, Any]:
    cur = await conn.execute(
        "select * from tags where organization_id = %s and id = %s and deleted_at is null"
        " for update",
        (ctx.org.id, tag_id),
    )
    row = await cur.fetchone()
    if row is None:
        raise ApiError(404, "not_found")
    return dict(row)


async def update_tag(
    conn: Connection, ctx: OrgContext, tag_id: UUID, values: dict[str, Any]
) -> dict[str, Any]:
    current = await _tag(conn, ctx, tag_id)
    changes: dict[str, Any] = {}
    if "name" in values:
        name = " ".join(str(values["name"] or "").split())
        if not name or len(name) > MAX_NAME:
            raise ApiError(422, "invalid_tag_name")
        changes["name"] = name
    if "color" in values:
        changes["color"] = values["color"]
    changes = {k: v for k, v in changes.items() if current[k] != v}
    if not changes:
        return current
    try:
        async with conn.transaction():
            row = await update_scoped(conn, ctx, "tags", tag_id, changes)
    except psycopg.errors.UniqueViolation:
        raise ApiError(409, "tag_name_taken") from None
    assert row is not None  # noqa: S101 - locked above
    return dict(row)


async def delete_tag(conn: Connection, ctx: OrgContext, tag_id: UUID) -> None:
    await _tag(conn, ctx, tag_id)
    await conn.execute(
        "update tags set deleted_at = now(), deleted_by_user_id = %s, updated_by_user_id = %s"
        " where organization_id = %s and id = %s and deleted_at is null",
        (ctx.user.id, ctx.user.id, ctx.org.id, tag_id),
    )


async def merge_tag(conn: Connection, ctx: OrgContext, tag_id: UUID, into_tag_id: UUID) -> int:
    """Move tag A's links to tag B and soft-delete A; returns how many records moved."""
    if tag_id == into_tag_id:
        raise ApiError(422, "invalid_field", details={"field": "into_tag_id", "reason": "same"})
    # Lock in id order so two opposite merges cannot deadlock.
    for locked in sorted((tag_id, into_tag_id), key=str):
        await _tag(conn, ctx, locked)
    moved = 0
    for table, parent, _ in JUNCTIONS:
        cur = await conn.execute(
            sql.SQL(
                "select {parent} as parent_id from {table} where organization_id = %s"
                " and tag_id = %s and deleted_at is null order by {parent}"
            ).format(table=sql.Identifier(table), parent=sql.Identifier(parent)),
            (ctx.org.id, tag_id),
        )
        for row in await cur.fetchall():
            await set_link(conn, ctx, table, parent, row["parent_id"], into_tag_id, present=True)
            await set_link(conn, ctx, table, parent, row["parent_id"], tag_id, present=False)
            moved += 1
    await delete_tag(conn, ctx, tag_id)
    return moved
