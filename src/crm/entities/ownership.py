"""Record ownership (Ansvarig, #30).

Every ownable entity (registered with `ownable=Ownable(...)`, its column added with
`crm_add_owner_column`) has one owner: an active member who can edit (Ägare,
Administratör or Medlem). New records default to their creator (`insert_scoped`).

- `count_owned_records` / `owned_record_counts`: live records a member owns (#26, #31).
- `set_owner`: assign one owner to many records (`records.write`).
- `owner_filter`: SQL fragments for lists and saved views (KUN): me, a user, empty,
  inactive (the owner is deactivated or a Läsare).
"""

from typing import Literal
from uuid import UUID

from psycopg import sql

from crm.auth.permissions import can, forbidden, permissions_for
from crm.core.errors import ApiError
from crm.entities.registry import REGISTRY, EntityType, RegistryError
from crm.tenant.context import OrgContext
from crm.tenant.tx import Connection

OwnerFilter = Literal["me", "user", "empty", "inactive"]


def ownable_entity(entity_type: str) -> EntityType:
    """The registered ownable entity, or 404."""
    try:
        entity = REGISTRY.get(entity_type)
    except RegistryError:
        raise ApiError(404, "not_found") from None
    if entity.ownable is None:
        raise ApiError(404, "not_found")
    return entity


def _live(entity: EntityType) -> sql.Composable:
    return sql.SQL(" and deleted_at is null") if entity.soft_deletable else sql.SQL("")


async def owned_record_counts(conn: Connection, ctx: OrgContext, user_id: UUID) -> dict[str, int]:
    """Live records the member owns, per ownable entity type."""
    counts: dict[str, int] = {}
    for entity in REGISTRY:
        if entity.ownable is None:
            continue
        query = sql.SQL(
            "select count(*) as n from {} where organization_id = %s and {} = %s"
        ).format(sql.Identifier(entity.table), sql.Identifier(entity.ownable.column)) + _live(
            entity
        )
        cur = await conn.execute(query, (ctx.org.id, user_id))
        row = await cur.fetchone()
        counts[entity.entity_type] = int(row["n"]) if row else 0
    return counts


async def count_owned_records(conn: Connection, ctx: OrgContext, user_id: UUID) -> int:
    return sum((await owned_record_counts(conn, ctx, user_id)).values())


async def can_own_records(conn: Connection, ctx: OrgContext, user_id: UUID) -> bool:
    """An active member of this organization whose role can edit records."""
    cur = await conn.execute(
        "select role from memberships where organization_id = %s and user_id = %s"
        " and status = 'active'",
        (ctx.org.id, user_id),
    )
    row = await cur.fetchone()
    return row is not None and "records.write" in permissions_for(row["role"])


async def set_owner(
    conn: Connection,
    ctx: OrgContext,
    entity_type: str,
    ids: list[UUID],
    user_id: UUID | None,
) -> int:
    """Make `user_id` (or nobody) the owner of these records; returns how many changed.

    422 `owner_not_assignable` unless the target is an active member who can edit.
    """
    entity = ownable_entity(entity_type)
    if not can(ctx, "records.write"):
        raise forbidden()
    if user_id is not None and not await can_own_records(conn, ctx, user_id):
        raise ApiError(422, "owner_not_assignable")
    assert entity.ownable is not None  # noqa: S101 - checked by ownable_entity
    column = sql.Identifier(entity.ownable.column)
    query = sql.SQL(
        "update {table} set {column} = %s, updated_by_user_id = %s"
        " where organization_id = %s and id = any(%s) and {column} is distinct from %s"
    ).format(table=sql.Identifier(entity.table), column=column) + _live(entity)
    cur = await conn.execute(query, (user_id, ctx.user.id, ctx.org.id, list(ids), user_id))
    return cur.rowcount


def owner_filter(
    ctx: OrgContext, entity: EntityType, kind: OwnerFilter, user_id: UUID | None = None
) -> sql.Composable:
    """A WHERE fragment on the entity's owner column (values are embedded as literals)."""
    if entity.ownable is None:
        raise ValueError(f"{entity.entity_type} is not ownable")
    column = sql.Identifier(entity.ownable.column)
    if kind == "me":
        return sql.SQL("{} = {}").format(column, sql.Literal(ctx.user.id))
    if kind == "user":
        if user_id is None:
            raise ValueError("owner filter 'user' needs a user id")
        return sql.SQL("{} = {}").format(column, sql.Literal(user_id))
    if kind == "empty":
        return sql.SQL("{} is null").format(column)
    # Inactive: the owner can no longer work with the record (deactivated or Läsare).
    return sql.SQL(
        "{column} in (select m.user_id from memberships m where m.organization_id = {org}"
        " and (m.status <> 'active' or m.role = 'read_only'))"
    ).format(column=column, org=sql.Literal(ctx.org.id))
