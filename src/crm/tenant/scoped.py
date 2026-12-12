"""Org-scoped SQL helpers for tables that follow the org-scoped table convention.

Every query filters `organization_id = ctx.org.id` explicitly, although row-level
security filters too: two independent layers (R3). Table and column names go through
`psycopg.sql.Identifier`; values are always parameters.

- `fetch_one_scoped`: another organization's id behaves exactly like an unknown id.
- `list_scoped`: soft-deleted rows only with `include_deleted=True`.
- `insert_scoped`: `organization_id`, `created_by_user_id` and `updated_by_user_id` always
  come from the context, whatever `values` says; ownable entities default to the creator
  as owner (#30).
- `update_scoped`: with `expected_updated_at` (the optimistic-concurrency token), a row
  that changed in the meantime raises `StaleWriteError` (HTTP 409 `stale_write`) and
  nothing is written.
"""

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any
from uuid import UUID

from psycopg import sql

from crm.core.errors import ApiError
from crm.entities.registry import REGISTRY
from crm.tenant.context import OrgContext
from crm.tenant.tx import Connection

Row = dict[str, Any]

# Columns the helpers own; values for them are ignored.
_MANAGED = frozenset(
    {
        "id",
        "organization_id",
        "created_at",
        "created_by_user_id",
        "updated_at",
        "updated_by_user_id",
    }
)


class StaleWriteError(ApiError):
    """Someone else changed the row since the client read it."""

    def __init__(self) -> None:
        super().__init__(409, "stale_write")


def _columns(values: Mapping[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in values.items() if k not in _MANAGED}


async def fetch_one_scoped(
    conn: Connection,
    ctx: OrgContext,
    table: str,
    id: UUID,
    *,
    include_deleted: bool = False,
) -> Row | None:
    query = sql.SQL("select * from {} where organization_id = %s and id = %s").format(
        sql.Identifier(table)
    )
    if not include_deleted:
        query += sql.SQL(" and deleted_at is null")
    cur = await conn.execute(query, (ctx.org.id, id))
    return await cur.fetchone()


async def list_scoped(
    conn: Connection,
    ctx: OrgContext,
    table: str,
    *,
    where: Mapping[str, Any] | None = None,
    order_by: Sequence[str] = ("created_at", "id"),
    limit: int | None = None,
    include_deleted: bool = False,
) -> list[Row]:
    """Equality filters in `where`; `order_by` column names (ascending)."""
    conditions = [sql.SQL("organization_id = %s")]
    params: list[Any] = [ctx.org.id]
    if not include_deleted:
        conditions.append(sql.SQL("deleted_at is null"))
    for column, value in (where or {}).items():
        conditions.append(sql.SQL("{} = %s").format(sql.Identifier(column)))
        params.append(value)
    query = sql.SQL("select * from {} where {} order by {}").format(
        sql.Identifier(table),
        sql.SQL(" and ").join(conditions),
        sql.SQL(", ").join(sql.Identifier(c) for c in order_by),
    )
    if limit is not None:
        query += sql.SQL(" limit %s")
        params.append(limit)
    cur = await conn.execute(query, params)
    return await cur.fetchall()


async def insert_scoped(
    conn: Connection, ctx: OrgContext, table: str, values: Mapping[str, Any]
) -> Row:
    row = {
        **_columns(values),
        "organization_id": ctx.org.id,
        "created_by_user_id": ctx.user.id,
        "updated_by_user_id": ctx.user.id,
    }
    # Ownable entities (#30): the creator is the owner unless the caller names one (an
    # import or a job passes an explicit owner or None). The platform admin in a support
    # session (#33) is no member and never becomes an owner: the record has none.
    entity = REGISTRY.by_table(table)
    if entity is not None and entity.ownable is not None:
        row.setdefault(
            entity.ownable.column, None if getattr(ctx, "support", None) else ctx.user.id
        )
    query = sql.SQL("insert into {} ({}) values ({}) returning *").format(
        sql.Identifier(table),
        sql.SQL(", ").join(sql.Identifier(c) for c in row),
        sql.SQL(", ").join(sql.Placeholder() for _ in row),
    )
    cur = await conn.execute(query, list(row.values()))
    inserted = await cur.fetchone()
    if inserted is None:  # insert ... returning always returns the row
        raise RuntimeError("insert returned no row")
    return inserted


async def update_scoped(
    conn: Connection,
    ctx: OrgContext,
    table: str,
    id: UUID,
    values: Mapping[str, Any],
    *,
    expected_updated_at: datetime | None = None,
) -> Row | None:
    """Update a live row; None when it does not exist (in this organization).

    `updated_at` is set by the table's `set_updated_at()` trigger.
    """
    changes = {**_columns(values), "updated_by_user_id": ctx.user.id}
    query = sql.SQL(
        "update {} set {} where organization_id = %s and id = %s and deleted_at is null"
    ).format(
        sql.Identifier(table),
        sql.SQL(", ").join(sql.SQL("{} = %s").format(sql.Identifier(c)) for c in changes),
    )
    params: list[Any] = [*changes.values(), ctx.org.id, id]
    if expected_updated_at is not None:
        query += sql.SQL(" and updated_at = %s")
        params.append(expected_updated_at)
    query += sql.SQL(" returning *")
    cur = await conn.execute(query, params)
    updated = await cur.fetchone()
    stale = (
        updated is None
        and expected_updated_at is not None
        and await fetch_one_scoped(conn, ctx, table, id) is not None
    )
    if stale:
        raise StaleWriteError
    return updated
