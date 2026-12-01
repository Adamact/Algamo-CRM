"""The Papperskorg: deleted records of every soft-deletable entity type, newest first.

One `UNION ALL` over the registry's soft-deletable tables, filtered by organization
(explicitly and by RLS). Members with `trash.read_own` see what they deleted; owners and
admins (`trash.read_all`) see everything and may filter by who deleted it. Cursor
pagination on `(deleted_at, id)`.
"""

import base64
import binascii
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from psycopg import sql

from crm.auth.permissions import can, forbidden
from crm.core.errors import ApiError
from crm.entities.registry import REGISTRY, EntityType
from crm.tenant.context import OrgContext
from crm.tenant.tx import Connection

PAGE_SIZE = 50


@dataclass(frozen=True)
class Cursor:
    deleted_at: datetime
    id: UUID

    def encode(self) -> str:
        raw = f"{self.deleted_at.isoformat()}|{self.id}".encode()
        return base64.urlsafe_b64encode(raw).decode().rstrip("=")

    @classmethod
    def decode(cls, value: str) -> "Cursor":
        try:
            raw = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4)).decode()
            when, ident = raw.split("|", 1)
            return cls(datetime.fromisoformat(when), UUID(ident))
        except (ValueError, binascii.Error, UnicodeDecodeError):
            raise ApiError(422, "validation_error") from None


def soft_deletable_types() -> list[EntityType]:
    return [entity for entity in REGISTRY if entity.soft_deletable]


def _escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


async def list_trash(
    conn: Connection,
    ctx: OrgContext,
    *,
    types: list[str] | None = None,
    q: str | None = None,
    deleted_by: UUID | None = None,
    cursor: str | None = None,
    limit: int = PAGE_SIZE,
) -> dict[str, Any]:
    if can(ctx, "trash.read_all"):
        only_by = deleted_by
    elif can(ctx, "trash.read_own"):
        # Members see their own deletions only, whatever they ask for.
        only_by = ctx.user.id
    else:
        raise forbidden()

    entities = [
        entity for entity in soft_deletable_types() if not types or entity.entity_type in types
    ]
    if not entities:
        return {"items": [], "next_cursor": None}

    parts = [
        sql.SQL(
            "select id, {entity_type}::text as entity_type, ({display})::text as name,"
            " deleted_at, deleted_by_user_id, {merged} as merged_into_id from {table}"
            " where organization_id = %(org)s and deleted_at is not null"
        ).format(
            entity_type=sql.Literal(entity.entity_type),
            display=sql.SQL(entity.display_sql),
            table=sql.Identifier(entity.table),
            # A merged company or contact (#62) comes back by undoing the merge instead.
            merged=sql.SQL(
                "merged_into_id" if entity.table in ("companies", "people") else "null::uuid"
            ),
        )
        for entity in entities
    ]
    conditions: list[sql.Composable] = [sql.SQL("true")]
    params: dict[str, Any] = {"org": ctx.org.id, "limit": limit + 1}
    if only_by is not None:
        conditions.append(sql.SQL("t.deleted_by_user_id = %(by)s"))
        params["by"] = only_by
    if q and q.strip():
        # ICU lower() folds Å/Ä/Ö whatever the database's ctype is.
        conditions.append(
            sql.SQL(
                """lower(t.name collate "sv-SE-x-icu") like lower(%(q)s collate "sv-SE-x-icu")"""
            )
        )
        params["q"] = f"%{_escape_like(q.strip())}%"
    if cursor:
        position = Cursor.decode(cursor)
        conditions.append(sql.SQL("(t.deleted_at, t.id) < (%(cursor_at)s, %(cursor_id)s)"))
        params["cursor_at"] = position.deleted_at
        params["cursor_id"] = position.id

    query = sql.SQL(
        """
        select t.id, t.entity_type, t.name, t.deleted_at, t.deleted_by_user_id, t.merged_into_id,
               u.display_name as deleted_by_name, m.status as deleted_by_status
        from ({union}) t
        left join users u on u.id = t.deleted_by_user_id
        left join memberships m
            on m.user_id = t.deleted_by_user_id and m.organization_id = %(org)s
        where {conditions}
        order by t.deleted_at desc, t.id desc
        limit %(limit)s
        """
    ).format(
        union=sql.SQL(" union all ").join(parts),
        conditions=sql.SQL(" and ").join(conditions),
    )
    cur = await conn.execute(query, params)
    rows = await cur.fetchall()

    page = rows[:limit]
    next_cursor = (
        Cursor(page[-1]["deleted_at"], page[-1]["id"]).encode() if len(rows) > limit else None
    )
    labels = {entity.entity_type: entity.label_key for entity in entities}
    return {
        "items": [
            {
                "id": str(row["id"]),
                "entity_type": row["entity_type"],
                "label_key": labels[row["entity_type"]],
                "name": row["name"],
                "deleted_at": row["deleted_at"].isoformat(),
                "merged_into_id": str(row["merged_into_id"]) if row["merged_into_id"] else None,
                "deleted_by": (
                    {
                        "id": str(row["deleted_by_user_id"]),
                        "name": row["deleted_by_name"],
                        "active": row["deleted_by_status"] == "active",
                    }
                    if row["deleted_by_user_id"]
                    else None
                ),
            }
            for row in page
        ],
        "next_cursor": next_cursor,
    }
