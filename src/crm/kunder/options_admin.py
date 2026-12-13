"""Select options in Inställningar → Fält och taggar (#46).

Admins add options, rename labels, recolor, reorder, choose the default and deactivate or
reactivate them, for every field the registry marks with `org_options` (Status, Bransch
and Leadkälla on Företag; Status on Kontaktpersoner; custom fields later, #47).

- `value` never changes; records store it, so renaming a label changes only the display.
- Options are never deleted, only deactivated. Records keep an inactive value; editors
  and new filters no longer offer it.
- System options (`is_system`, used by e-post and uppföljning) cannot be deactivated
  (`option_system`), and the default must be active (`option_default_inactive`).
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from psycopg import sql

from crm.core.errors import ApiError
from crm.entities.registry import REGISTRY
from crm.kunder import options
from crm.kunder.keys import unique_key
from crm.tenant.context import OrgContext
from crm.tenant.scoped import StaleWriteError, insert_scoped, update_scoped
from crm.tenant.tx import Connection

MAX_LABEL = 100


@dataclass(frozen=True)
class OptionField:
    object_type: str
    field_key: str
    label_key: str
    table: str
    column: str


def option_fields(object_type: str | None = None) -> list[OptionField]:
    """The registry's fields with per-org options, in registry order."""
    found = []
    for entity in REGISTRY:
        for name, spec in entity.fields.items():
            org = spec.org_options
            if org is None or spec.computed or spec.sql_expr is not None:
                continue
            if object_type is not None and org.object_type != object_type:
                continue
            found.append(
                OptionField(
                    org.object_type, org.field_key, f"{spec.label_key}.label", entity.table, name
                )
            )
    return found


def _field(object_type: str, field_key: str) -> OptionField:
    for candidate in option_fields(object_type):
        if candidate.field_key == field_key:
            return candidate
    raise ApiError(422, "invalid_field", details={"field": "field_key", "reason": "not_found"})


def _label(value: Any) -> str:
    if not isinstance(value, str) or not " ".join(value.split()):
        raise ApiError(422, "invalid_field", details={"field": "label", "reason": "required"})
    label = " ".join(value.split())
    if len(label) > MAX_LABEL:
        raise ApiError(422, "invalid_field", details={"field": "label", "reason": "too_long"})
    return label


async def _usage(conn: Connection, ctx: OrgContext, field: OptionField) -> dict[str, int]:
    cur = await conn.execute(
        sql.SQL(
            "select {col}::text as value, count(*) as n from {table}"
            " where organization_id = %s and deleted_at is null and {col} is not null"
            " group by {col}"
        ).format(col=sql.Identifier(field.column), table=sql.Identifier(field.table)),
        (ctx.org.id,),
    )
    return {row["value"]: int(row["n"]) for row in await cur.fetchall()}


async def settings(conn: Connection, ctx: OrgContext, object_type: str) -> list[dict[str, Any]]:
    """Every option field of `object_type` with its options, ids and usage counts."""
    result = []
    for field in option_fields(object_type):
        cur = await conn.execute(
            "select id, value, label, color, position, is_default, is_system, is_active,"
            " system_key, updated_at from field_options"
            " where organization_id = %s and object_type = %s and field_key = %s"
            " and deleted_at is null order by position, label",
            (ctx.org.id, field.object_type, field.field_key),
        )
        usage = await _usage(conn, ctx, field)
        result.append(
            {
                "field_key": field.field_key,
                "label_key": field.label_key,
                "options": [
                    {**dict(row), "id": str(row["id"]), "usage": usage.get(row["value"], 0)}
                    for row in await cur.fetchall()
                ],
            }
        )
    return result


async def _option(conn: Connection, ctx: OrgContext, option_id: UUID) -> dict[str, Any]:
    cur = await conn.execute(
        "select * from field_options where organization_id = %s and id = %s"
        " and deleted_at is null for update",
        (ctx.org.id, option_id),
    )
    row = await cur.fetchone()
    if row is None:
        raise ApiError(404, "not_found")
    return dict(row)


async def create_option(
    conn: Connection,
    ctx: OrgContext,
    *,
    object_type: str,
    field_key: str,
    label: Any,
    color: str | None,
) -> dict[str, Any]:
    field = _field(object_type, field_key)
    label = _label(label)
    cur = await conn.execute(
        "select value, position from field_options where organization_id = %s"
        " and object_type = %s and field_key = %s",
        (ctx.org.id, field.object_type, field.field_key),
    )
    rows = await cur.fetchall()
    value = unique_key(label, taken={row["value"] for row in rows}, fallback="option")
    row = await insert_scoped(
        conn,
        ctx,
        "field_options",
        {
            "object_type": field.object_type,
            "field_key": field.field_key,
            "value": value,
            "label": label,
            "color": color,
            "position": max((row["position"] for row in rows), default=-1) + 1,
        },
    )
    options.forget(conn)
    return dict(row)


async def update_option(
    conn: Connection,
    ctx: OrgContext,
    option_id: UUID,
    values: Mapping[str, Any],
    expected_updated_at: datetime | None,
) -> dict[str, Any]:
    """Rename, recolor, set the default, deactivate or reactivate. `value` never changes."""
    for immutable in ("value", "object_type", "field_key"):
        if immutable in values:
            raise ApiError(422, "immutable_field", details={"field": immutable})
    current = await _option(conn, ctx, option_id)
    if expected_updated_at is not None and current["updated_at"] != expected_updated_at:
        raise StaleWriteError
    changes: dict[str, Any] = {}
    if "label" in values:
        changes["label"] = _label(values["label"])
    if "color" in values:
        changes["color"] = values["color"]
    if "is_active" in values:
        changes["is_active"] = bool(values["is_active"])
    if "is_default" in values:
        changes["is_default"] = bool(values["is_default"])
    changes = {k: v for k, v in changes.items() if current[k] != v}
    active = changes.get("is_active", current["is_active"])
    default = changes.get("is_default", current["is_default"])
    if not active and current["is_system"]:
        raise ApiError(422, "option_system")
    if default and not active:
        raise ApiError(422, "option_default_inactive")
    if not changes:
        return current
    if changes.get("is_default"):
        await conn.execute(
            "update field_options set is_default = false, updated_by_user_id = %s"
            " where organization_id = %s and object_type = %s and field_key = %s"
            " and is_default and id <> %s and deleted_at is null",
            (ctx.user.id, ctx.org.id, current["object_type"], current["field_key"], option_id),
        )
    row = await update_scoped(conn, ctx, "field_options", option_id, changes)
    assert row is not None  # noqa: S101 - locked above
    options.forget(conn)
    return dict(row)


async def reorder_options(
    conn: Connection,
    ctx: OrgContext,
    *,
    object_type: str,
    field_key: str,
    option_ids: Sequence[UUID],
) -> None:
    """The field's options in the new order; exactly its live option ids, each once."""
    field = _field(object_type, field_key)
    cur = await conn.execute(
        "select id from field_options where organization_id = %s and object_type = %s"
        " and field_key = %s and deleted_at is null for update",
        (ctx.org.id, field.object_type, field.field_key),
    )
    live = {row["id"] for row in await cur.fetchall()}
    if not set(option_ids) <= live:
        raise ApiError(404, "not_found")
    if len(option_ids) != len(set(option_ids)) or set(option_ids) != live:
        raise ApiError(422, "invalid_field", details={"field": "option_ids", "reason": "mismatch"})
    # `position` is excluded from history.
    for position, option_id in enumerate(option_ids):
        await conn.execute(
            "update field_options set position = %s where organization_id = %s and id = %s"
            " and position is distinct from %s",
            (position, ctx.org.id, option_id, position),
        )
    options.forget(conn)
