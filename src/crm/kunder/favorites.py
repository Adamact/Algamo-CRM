"""Favorites (#43): each member's starred records and views, under Favoriter.

Favorites are personal navigation state: only their user sees them (API and timeline
guard), and they never show on record timelines. Unfavoriting soft-deletes the row and
favoriting again restores it. The sidebar list is one query: a `union all` over the three
record tables and `saved_views`, each filtered on organization and `deleted_at is null`,
so a favorite of a deleted record (or a private view the user cannot see) is hidden and
comes back in the same position when the record is restored.
"""

from typing import Any
from uuid import UUID

from psycopg import sql

from crm.core.errors import ApiError
from crm.entities.registry import REGISTRY, EntityType, FieldSpec
from crm.kunder.fractional import key_between
from crm.tenant.context import OrgContext
from crm.tenant.scoped import insert_scoped
from crm.tenant.tx import Connection

TARGET_TYPES = ("company", "person", "deal", "saved_view")

REGISTRY.register(
    EntityType(
        entity_type="favorite",
        table="favorites",
        label_key="entities.favorite",
        display_sql="target_type",
        href_template="/o/{org_slug}",
        fields={
            "target_type": FieldSpec("fields.favorite.target_type", "select", TARGET_TYPES),
        },
        private_rows=("true", "user_id"),
    )
)

# One branch per target type; every branch filters on the organization and live rows.
_TARGETS = sql.SQL("""
    select 'company' as target_type, c.id as target_id, c.name as name, null as object_type
      from companies c where c.organization_id = %(org)s and c.deleted_at is null
    union all
    select 'person', p.id,
           btrim(concat_ws(' ', p.first_name, p.last_name)), null
      from people p where p.organization_id = %(org)s and p.deleted_at is null
    union all
    select 'deal', d.id, d.name, null
      from deals d where d.organization_id = %(org)s and d.deleted_at is null
    union all
    select 'saved_view', v.id, v.name, v.object_type
      from saved_views v where v.organization_id = %(org)s and v.deleted_at is null
       and (v.visibility = 'organization' or v.owner_user_id = %(user)s)
""")

_LIST = sql.SQL("""
select f.id, f.target_type, f.target_id, f.position, t.name, t.object_type
  from favorites f
  join ({targets}) t on t.target_type = f.target_type and t.target_id = f.target_id
 where f.organization_id = %(org)s and f.user_id = %(user)s and f.deleted_at is null
 order by f.position, f.id
""").format(targets=_TARGETS)


def _params(ctx: OrgContext) -> dict[str, Any]:
    return {"org": ctx.org.id, "user": ctx.user.id}


def present(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "target_type": row["target_type"],
        "target_id": str(row["target_id"]),
        "name": row["name"],
        "object_type": row["object_type"],
        "position": row["position"],
    }


async def list_favorites(conn: Connection, ctx: OrgContext) -> list[dict[str, Any]]:
    cur = await conn.execute(_LIST, _params(ctx))
    return [present(dict(row)) for row in await cur.fetchall()]


async def _target_visible(
    conn: Connection, ctx: OrgContext, target_type: str, target_id: UUID
) -> bool:
    cur = await conn.execute(
        sql.SQL(
            "select 1 from ({}) t where t.target_type = %(type)s and t.target_id = %(id)s"
        ).format(_TARGETS),
        {**_params(ctx), "type": target_type, "id": target_id},
    )
    return await cur.fetchone() is not None


async def _last_position(conn: Connection, ctx: OrgContext) -> str | None:
    cur = await conn.execute(
        "select max(position) as last from favorites where organization_id = %s"
        " and user_id = %s and deleted_at is null",
        (ctx.org.id, ctx.user.id),
    )
    row = await cur.fetchone()
    return row["last"] if row else None


async def add_favorite(
    conn: Connection, ctx: OrgContext, target_type: str, target_id: UUID
) -> UUID:
    """Star a record or view (idempotent); returns the favorite's id."""
    if not await _target_visible(conn, ctx, target_type, target_id):
        raise ApiError(404, "not_found")
    cur = await conn.execute(
        "select id, deleted_at from favorites where organization_id = %s and user_id = %s"
        " and target_type = %s and target_id = %s order by deleted_at nulls first,"
        " deleted_at desc limit 1 for update",
        (ctx.org.id, ctx.user.id, target_type, target_id),
    )
    row = await cur.fetchone()
    if row is not None and row["deleted_at"] is None:
        return row["id"]
    position = key_between(await _last_position(conn, ctx), None)
    if row is not None:
        await conn.execute(
            "update favorites set deleted_at = null, deleted_by_user_id = null, position = %s,"
            " updated_by_user_id = %s where id = %s",
            (position, ctx.user.id, row["id"]),
        )
        return row["id"]
    inserted = await insert_scoped(
        conn,
        ctx,
        "favorites",
        {
            "user_id": ctx.user.id,
            "target_type": target_type,
            "target_id": target_id,
            "position": position,
        },
    )
    return inserted["id"]


async def _own(conn: Connection, ctx: OrgContext, favorite_id: UUID) -> dict[str, Any]:
    cur = await conn.execute(
        "select * from favorites where organization_id = %s and user_id = %s and id = %s"
        " and deleted_at is null for update",
        (ctx.org.id, ctx.user.id, favorite_id),
    )
    row = await cur.fetchone()
    if row is None:
        raise ApiError(404, "not_found")
    return dict(row)


async def remove_favorite(conn: Connection, ctx: OrgContext, favorite_id: UUID) -> None:
    await _own(conn, ctx, favorite_id)
    await conn.execute(
        "update favorites set deleted_at = now(), deleted_by_user_id = %s,"
        " updated_by_user_id = %s where id = %s",
        (ctx.user.id, ctx.user.id, favorite_id),
    )


async def move_favorite(
    conn: Connection,
    ctx: OrgContext,
    favorite_id: UUID,
    *,
    before_id: UUID | None,
    after_id: UUID | None,
) -> None:
    """Place the favorite directly after `after_id` or directly before `before_id`
    (neither: last). Positions are fractional keys, so no other row changes."""
    await _own(conn, ctx, favorite_id)
    cur = await conn.execute(
        "select id, position from favorites where organization_id = %s and user_id = %s"
        " and deleted_at is null and id <> %s order by position, id",
        (ctx.org.id, ctx.user.id, favorite_id),
    )
    others = [(row["id"], row["position"]) for row in await cur.fetchall()]
    ids = [i for i, _ in others]
    if after_id is not None:
        if after_id not in ids:
            raise ApiError(404, "not_found")
        index = ids.index(after_id) + 1
    elif before_id is not None:
        if before_id not in ids:
            raise ApiError(404, "not_found")
        index = ids.index(before_id)
    else:
        index = len(others)
    lower = others[index - 1][1] if index > 0 else None
    upper = others[index][1] if index < len(others) else None
    if lower is not None and upper is not None and lower >= upper:
        upper = None  # Equal keys (concurrent moves): place after `lower`.
    await conn.execute(
        "update favorites set position = %s, updated_by_user_id = %s where id = %s",
        (key_between(lower, upper), ctx.user.id, favorite_id),
    )
