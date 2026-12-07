"""Soft delete and restore for every soft-deletable entity in the registry (R4, #21).

Nothing is hard-deleted: `soft_delete` sets `deleted_at` / `deleted_by_user_id`, and
`restore` clears them. The history trigger writes the `deleted` / `restored` events. Both
are idempotent: deleting a deleted row or restoring an active one changes nothing and
writes no history (the `deleted_at` predicate in the update).

Run them inside `org_tx(ctx)`; they filter by `organization_id` explicitly as well.
"""

from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

import psycopg
from psycopg import sql

from crm.auth.permissions import can, forbidden
from crm.core.errors import ApiError
from crm.entities.registry import REGISTRY, EntityType, RegistryError
from crm.tenant.context import OrgContext
from crm.tenant.tx import Connection


def soft_deletable(entity_type: str) -> EntityType:
    """The registered entity, or 404 when unknown or not soft-deletable."""
    try:
        entity = REGISTRY.get(entity_type)
    except RegistryError:
        raise ApiError(404, "not_found") from None
    if not entity.soft_deletable:
        raise ApiError(404, "not_found")
    return entity


def ensure_may_restore(ctx: OrgContext, deleted_by_user_id: object) -> None:
    """`records.restore_any`, or `records.restore_own` for a row the caller deleted. For
    entity endpoints that restore one row without going through `restore`."""
    if can(ctx, "records.restore_any"):
        return
    if not can(ctx, "records.restore_own") or deleted_by_user_id != ctx.user.id:
        raise forbidden()


async def soft_delete(conn: Connection, ctx: OrgContext, entity_type: str, ids: list[UUID]) -> int:
    """Move rows to the Papperskorg. Returns how many were deleted now."""
    entity = soft_deletable(entity_type)
    if not can(ctx, "records.delete"):
        raise forbidden()
    cur = await conn.execute(
        sql.SQL(
            "update {} set deleted_at = now(), deleted_by_user_id = %s"
            " where organization_id = %s and id = any(%s) and deleted_at is null"
        ).format(sql.Identifier(entity.table)),
        (ctx.user.id, ctx.org.id, list(ids)),
    )
    return cur.rowcount


@dataclass
class RestoreResult:
    restored: list[UUID] = field(default_factory=list)
    # Per id: {"code": "forbidden" | "restore_conflict" | "needs_parent_restore", ...}
    failed: dict[UUID, dict[str, Any]] = field(default_factory=dict)


async def _deleted_rows(
    conn: Connection, ctx: OrgContext, entity: EntityType, ids: list[UUID]
) -> list[dict[str, Any]]:
    cur = await conn.execute(
        sql.SQL(
            "select *, ({}) as display_name from {}"
            " where organization_id = %s and id = any(%s) and deleted_at is not null"
        ).format(sql.SQL(entity.display_sql), sql.Identifier(entity.table)),
        (ctx.org.id, list(ids)),
    )
    return await cur.fetchall()


async def _deleted_parent(
    conn: Connection, ctx: OrgContext, entity: EntityType, row: dict[str, Any]
) -> tuple[EntityType, dict[str, Any]] | None:
    """The first parent (registry parent_refs) of `row` that is in the Papperskorg."""
    for ref in entity.parent_refs:
        parent_id = row.get(ref.column)
        if parent_id is None or ref.entity_type not in REGISTRY:
            continue
        parent = REGISTRY.get(ref.entity_type)
        if not parent.soft_deletable:
            continue
        [parent_row] = await _deleted_rows(conn, ctx, parent, [parent_id]) or [None]
        if parent_row is not None:
            return parent, parent_row
    return None


async def _conflict(
    conn: Connection,
    ctx: OrgContext,
    entity: EntityType,
    row: dict[str, Any],
    error: psycopg.errors.UniqueViolation,
) -> dict[str, Any]:
    constraint = error.diag.constraint_name or ""
    columns = entity.unique_constraints.get(constraint, ())
    business = [c for c in columns if c != "organization_id"]
    active_id = None
    if business:
        cur = await conn.execute(
            sql.SQL(
                "select id from {} where organization_id = %s and deleted_at is null and {}"
            ).format(
                sql.Identifier(entity.table),
                sql.SQL(" and ").join(
                    sql.SQL("lower({}::text) = lower(%s::text)").format(sql.Identifier(c))
                    for c in business
                ),
            ),
            (ctx.org.id, *(row[c] for c in business)),
        )
        match = await cur.fetchone()
        active_id = str(match["id"]) if match else None
    field_name = business[0] if business else None
    spec = entity.fields.get(field_name) if field_name else None
    return {
        "code": "restore_conflict",
        "field": field_name,
        "field_label_key": spec.label_key if spec else None,
        "active_id": active_id,
    }


async def restore(
    conn: Connection,
    ctx: OrgContext,
    entity_type: str,
    ids: list[UUID],
    *,
    restore_parents: bool | None = None,
) -> RestoreResult:
    """Restore rows from the Papperskorg, each on its own savepoint.

    `records.restore_any` restores anything; `records.restore_own` only rows the caller
    deleted. A parent (registry `parent_refs`) still in the Papperskorg needs a decision:
    `restore_parents=None` fails with `needs_parent_restore` (the UI asks), `True`
    restores the parent too ("Återställ båda"), `False` restores only this row ("Endast
    denna"). A row whose business key is now used by an active row fails with
    `restore_conflict`; nothing changes for it.
    """
    entity = soft_deletable(entity_type)
    restore_any = can(ctx, "records.restore_any")
    if not restore_any and not can(ctx, "records.restore_own"):
        raise forbidden()
    result = RestoreResult()

    for row in await _deleted_rows(conn, ctx, entity, ids):
        if not restore_any and row["deleted_by_user_id"] != ctx.user.id:
            result.failed[row["id"]] = {"code": "forbidden"}
            continue
        if row.get("merged_into_id") is not None:
            # Merged (#62): it comes back by undoing the merge, which moves its relations.
            result.failed[row["id"]] = {"code": "merged", "survivor_id": str(row["merged_into_id"])}
            continue
        try:
            async with conn.transaction():
                blocked = (
                    await _deleted_parent(conn, ctx, entity, row)
                    if restore_parents is not False
                    else None
                )
                if blocked is not None:
                    parent, parent_row = blocked
                    if restore_parents is None:
                        result.failed[row["id"]] = {
                            "code": "needs_parent_restore",
                            "parent_type": parent.entity_type,
                            "parent_id": str(parent_row["id"]),
                            "parent_name": parent_row["display_name"],
                        }
                        continue
                    parent_result = await restore(
                        conn, ctx, parent.entity_type, [parent_row["id"]], restore_parents=True
                    )
                    if parent_result.failed:
                        result.failed[row["id"]] = next(iter(parent_result.failed.values()))
                        continue
                await conn.execute(
                    sql.SQL(
                        "update {} set deleted_at = null, deleted_by_user_id = null"
                        " where organization_id = %s and id = %s and deleted_at is not null"
                    ).format(sql.Identifier(entity.table)),
                    (ctx.org.id, row["id"]),
                )
        except psycopg.errors.UniqueViolation as error:
            result.failed[row["id"]] = await _conflict(conn, ctx, entity, row, error)
            continue
        result.restored.append(row["id"])
    return result
