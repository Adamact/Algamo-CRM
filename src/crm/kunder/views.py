"""Saved views (#43): shared and private table/kanban setups per object type.

Rules:
- Private views are visible to and editable by their owner only (everyone else gets 404).
- Shared views are visible to the whole organization and editable by their owner (with
  `records.write`) or an org admin. A Läsare can use and create private views only.
- System views (`Alla företag` …) cannot be renamed, made private or deleted.
- When a shared view's owner is deactivated, the view stays and admins edit it.
"""

from typing import Any
from uuid import UUID

from psycopg import sql
from psycopg.errors import UniqueViolation
from psycopg.types.json import Jsonb

from crm.auth.permissions import can
from crm.core.errors import ApiError
from crm.entities.registry import REGISTRY, EntityType, FieldSpec
from crm.kunder.custom_fields import org_entity
from crm.kunder.templates import register_template_part
from crm.kunder.view_config import default_config, validate_config
from crm.tenant.context import OrgContext
from crm.tenant.org_creation import TEMPLATES
from crm.tenant.scoped import insert_scoped, update_scoped
from crm.tenant.support_access import refuse_support_session
from crm.tenant.tx import Connection

OBJECT_TYPES = ("company", "person", "deal")
VISIBILITIES = ("organization", "private")
LAYOUTS = ("table", "kanban")

_F = "fields.saved_view"

SAVED_VIEW = REGISTRY.register(
    EntityType(
        entity_type="saved_view",
        table="saved_views",
        label_key="entities.saved_view",
        display_sql="name",
        href_template="/o/{org_slug}/views/{id}",
        fields={
            "name": FieldSpec(f"{_F}.name", "text"),
            "visibility": FieldSpec(f"{_F}.visibility", "select", VISIBILITIES),
            "layout": FieldSpec(f"{_F}.layout", "select", LAYOUTS),
            "config": FieldSpec(f"{_F}.config", "longtext"),
        },
        private_rows=("visibility = 'private'", "owner_user_id"),
    )
)

# Seeded per organization (every template): the system views and the "Mina" views whose
# `Ansvarig är jag` filter resolves to the viewer.
SEEDED = (
    ("company", "Alla företag", True, []),
    ("person", "Alla kontaktpersoner", True, []),
    ("deal", "Alla affärer", True, []),
    ("company", "Mina företag", False, [{"field": "owner_user_id", "op": "me"}]),
    ("person", "Mina kontaktpersoner", False, [{"field": "owner_user_id", "op": "me"}]),
    ("deal", "Mina affärer", False, [{"field": "owner_user_id", "op": "me"}]),
)


async def seed_views(conn: Connection, org_id: UUID) -> None:
    for object_type, name, is_system, filters in SEEDED:
        await conn.execute(
            "insert into saved_views (organization_id, object_type, name, visibility,"
            " is_system, position, config) values (%s, %s, %s, 'organization', %s, %s, %s)"
            " on conflict (organization_id, object_type, lower(name))"
            " where visibility = 'organization' and deleted_at is null do nothing",
            (
                org_id,
                object_type,
                name,
                is_system,
                0 if is_system else 1,
                Jsonb(default_config(filters=filters)),
            ),
        )


for _template in TEMPLATES:
    register_template_part(_template, seed_views)


def is_admin(ctx: OrgContext) -> bool:
    return can(ctx, "members.manage")


def may_edit(ctx: OrgContext, view: dict[str, Any]) -> bool:
    if view["visibility"] == "private":
        return view["owner_user_id"] == ctx.user.id
    if is_admin(ctx):
        return True
    return view["owner_user_id"] == ctx.user.id and can(ctx, "records.write")


def present(ctx: OrgContext, view: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(view["id"]),
        "object_type": view["object_type"],
        "name": view["name"],
        "layout": view["layout"],
        "visibility": view["visibility"],
        "is_system": view["is_system"],
        "owner_user_id": str(view["owner_user_id"]) if view["owner_user_id"] else None,
        "position": view["position"],
        "config": view["config"],
        "can_edit": may_edit(ctx, view),
        "updated_at": view["updated_at"].isoformat(),
    }


_VISIBLE = sql.SQL(
    " organization_id = %(org)s and deleted_at is null"
    " and (visibility = 'organization' or owner_user_id = %(user)s)"
)


async def list_views(conn: Connection, ctx: OrgContext, object_type: str | None) -> list[dict]:
    params: dict[str, Any] = {"org": ctx.org.id, "user": ctx.user.id, "type": object_type}
    query = sql.SQL(
        "select * from saved_views where{} and (%(type)s::text is null or object_type = %(type)s)"
        " order by is_system desc, visibility, position nulls last, lower(name)"
    ).format(_VISIBLE)
    cur = await conn.execute(query, params)
    return [dict(row) for row in await cur.fetchall()]


async def visible_view(conn: Connection, ctx: OrgContext, view_id: UUID) -> dict[str, Any]:
    cur = await conn.execute(
        sql.SQL("select * from saved_views where id = %(id)s and{} for update").format(_VISIBLE),
        {"id": view_id, "org": ctx.org.id, "user": ctx.user.id},
    )
    row = await cur.fetchone()
    if row is None:
        raise ApiError(404, "not_found")
    return dict(row)


def _clean_name(name: str) -> str:
    name = name.strip()
    if not 1 <= len(name) <= 100:
        raise ApiError(422, "invalid_field", details={"field": "name", "reason": "length"})
    return name


def _need_shared_rights(ctx: OrgContext) -> None:
    if not can(ctx, "records.write"):
        raise ApiError(403, "forbidden")


async def _write(conn: Connection, op: Any) -> dict[str, Any]:
    try:
        async with conn.transaction():
            return dict(await op)
    except UniqueViolation:
        raise ApiError(409, "view_name_taken") from None


async def create_view(
    conn: Connection,
    ctx: OrgContext,
    *,
    object_type: str,
    name: str,
    visibility: str,
    layout: str,
    config: Any,
) -> dict[str, Any]:
    # A saved view belongs to a member; a support session (#33) has no membership.
    refuse_support_session(ctx)
    if visibility == "organization":
        _need_shared_rights(ctx)
    values = {
        "object_type": object_type,
        "name": _clean_name(name),
        "visibility": visibility,
        "layout": layout,
        "owner_user_id": ctx.user.id,
        "config": Jsonb(
            validate_config(ctx, object_type, config, await org_entity(conn, ctx, object_type))
        ),
    }
    return await _write(conn, insert_scoped(conn, ctx, "saved_views", values))


async def update_view(
    conn: Connection, ctx: OrgContext, view_id: UUID, changes: dict[str, Any]
) -> dict[str, Any]:
    view = await visible_view(conn, ctx, view_id)
    if not may_edit(ctx, view):
        raise ApiError(403, "forbidden")
    values: dict[str, Any] = {}
    if "name" in changes and changes["name"] != view["name"]:
        if view["is_system"]:
            raise ApiError(409, "system_view")
        values["name"] = _clean_name(changes["name"])
    if "visibility" in changes and changes["visibility"] != view["visibility"]:
        if view["is_system"]:
            raise ApiError(409, "system_view")
        if changes["visibility"] == "organization":
            _need_shared_rights(ctx)
        elif view["owner_user_id"] is None:
            # A seeded shared view has no owner; making it private needs one.
            refuse_support_session(ctx)
            values["owner_user_id"] = ctx.user.id
        values["visibility"] = changes["visibility"]
    if "layout" in changes:
        values["layout"] = changes["layout"]
    if "config" in changes:
        entity = await org_entity(conn, ctx, view["object_type"])
        values["config"] = Jsonb(
            validate_config(ctx, view["object_type"], changes["config"], entity)
        )
    if not values:
        return view
    row = await _write(conn, update_scoped(conn, ctx, "saved_views", view_id, values))
    return row


async def delete_view(conn: Connection, ctx: OrgContext, view_id: UUID) -> None:
    view = await visible_view(conn, ctx, view_id)
    if view["is_system"]:
        raise ApiError(409, "system_view")
    if not may_edit(ctx, view):
        raise ApiError(403, "forbidden")
    await conn.execute(
        "update saved_views set deleted_at = now(), deleted_by_user_id = %s,"
        " updated_by_user_id = %s where organization_id = %s and id = %s",
        (ctx.user.id, ctx.user.id, ctx.org.id, view_id),
    )
    # Favorites of the view stay; the sidebar's join hides them (#43).


async def duplicate_view(conn: Connection, ctx: OrgContext, view_id: UUID) -> dict[str, Any]:
    """A private copy for the caller, named "<namn> (kopia)", "(kopia 2)" …"""
    refuse_support_session(ctx)
    view = await visible_view(conn, ctx, view_id)
    cur = await conn.execute(
        "select lower(name) as name from saved_views where organization_id = %s"
        " and object_type = %s and owner_user_id = %s and visibility = 'private'"
        " and deleted_at is null",
        (ctx.org.id, view["object_type"], ctx.user.id),
    )
    taken = {row["name"] for row in await cur.fetchall()}
    base = view["name"][:88]
    name, n = f"{base} (kopia)", 2
    while name.lower() in taken:
        name, n = f"{base} (kopia {n})", n + 1
    values = {
        "object_type": view["object_type"],
        "name": name,
        "visibility": "private",
        "layout": view["layout"],
        "owner_user_id": ctx.user.id,
        "config": Jsonb(view["config"]),
    }
    return await _write(conn, insert_scoped(conn, ctx, "saved_views", values))
