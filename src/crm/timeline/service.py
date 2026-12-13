"""Load one record's timeline: merged field history plus the registered sources.

The field history of one record is small (hundreds of rows), so it is loaded whole and
merged in Python (merge.py), which keeps grouping identical on every page. Pages are cut
by the cursor `(occurred_at, id)`, newest first; identical timestamps are ordered by id.
"""

import base64
import binascii
import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from psycopg import sql

from crm.entities.registry import EntityType
from crm.timeline.merge import RawEvent, merge_events
from crm.timeline.sources import SOURCES, Connection, CursorKey, SourceQuery, TimelineItem

DEFAULT_LIMIT = 50
MAX_LIMIT = 100
# Guard against a runaway record; a real one is far below it.
MAX_HISTORY_ROWS = 20_000


class InvalidCursor(ValueError):
    pass


def encode_cursor(key: CursorKey) -> str:
    raw = json.dumps([key[0].isoformat(), str(key[1])]).encode()
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def decode_cursor(cursor: str) -> CursorKey:
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))
        stamp, item_id = json.loads(raw)
        parsed = datetime.fromisoformat(stamp)
        if parsed.tzinfo is None:
            raise ValueError("naive")
        return (parsed, UUID(item_id))
    except (binascii.Error, ValueError, TypeError):
        raise InvalidCursor(cursor) from None


async def entity_exists(
    conn: Connection,
    entity: EntityType,
    org_id: UUID,
    entity_id: UUID,
    user_id: UUID | None = None,
) -> bool:
    """The record exists in this organization (soft-deleted ones included) and, for an
    entity with `private_rows`, the user may see it."""
    if entity.table == "organizations":
        return entity_id == org_id
    query = sql.SQL("select 1 from {} where id = %s and organization_id = %s").format(
        sql.Identifier(entity.table)
    )
    params: list[object] = [entity_id, org_id]
    if entity.private_rows is not None:
        condition, owner = entity.private_rows
        query = sql.SQL("{} and not (({}) and {} is distinct from %s)").format(
            query,
            sql.SQL(condition),
            sql.Identifier(owner),  # type: ignore[arg-type]
        )
        params.append(user_id)
    cur = await conn.execute(query, params)
    return await cur.fetchone() is not None


async def _history(
    conn: Connection, entity: EntityType, org_id: UUID, entity_id: UUID
) -> list[TimelineItem]:
    """The record's field history, plus (#62) that of every record merged into it,
    labelled `merged_from` ("Från sammanslagen post: X"); history is never rewritten."""
    sources: list[tuple[UUID, dict[str, Any] | None]] = [(entity_id, None)]
    if entity.entity_type in ("company", "person"):
        from crm.merge.service import merged_into_chain

        for merged_id in await merged_into_chain(conn, org_id, entity.entity_type, entity_id):
            cur = await conn.execute(
                sql.SQL(
                    "select ({}) as name from {} where organization_id = %s and id = %s"
                ).format(
                    sql.SQL(entity.display_sql),  # type: ignore[arg-type]
                    sql.Identifier(entity.table),
                ),
                (org_id, merged_id),
            )
            row = await cur.fetchone()
            sources.append(
                (merged_id, {"id": str(merged_id), "name": row["name"] if row else None})
            )
    items = []
    for source_id, merged_from in sources:
        cur = await conn.execute(
            """
            select id, occurred_at, action, field, old_value, new_value, actor_type,
                   actor_user_id, source, tx_id, source_ref, source_detail
            from record_events
            where organization_id = %s and entity_type = %s and entity_id = %s
            order by occurred_at desc, id desc
            limit %s
            """,
            (org_id, entity.entity_type, source_id, MAX_HISTORY_ROWS),
        )
        rows = [RawEvent.from_row(row) for row in await cur.fetchall()]
        for group in merge_events(rows, field_order=list(entity.fields)):
            payload: dict[str, Any] = {
                "action": group.action,
                "entity_type": entity.entity_type,
                "changes": [
                    {"field": change.field, "old": change.old, "new": change.new}
                    for change in group.changes
                ],
                "event_count": len(group.event_ids),
            }
            if merged_from is not None:
                payload["merged_from"] = merged_from
            if group.source_ref is not None:
                # "… från kunder_2024.xlsx (rad 14)" (#60).
                payload["source_ref"] = group.source_ref
                payload["source_detail"] = group.source_detail
            items.append(
                TimelineItem(
                    kind="history",
                    id=group.oldest_id,
                    occurred_at=group.newest_at,
                    actor_type=group.actor_type,
                    actor_user_id=group.actor_user_id,
                    source=group.source,
                    payload=payload,
                    sort_key=group.key,
                )
            )
    return items


@dataclass(frozen=True)
class TimelinePage:
    items: list[TimelineItem]
    next_cursor: str | None


async def load_timeline(
    conn: Connection,
    entity: EntityType,
    org_id: UUID,
    entity_id: UUID,
    *,
    before: CursorKey | None = None,
    limit: int = DEFAULT_LIMIT,
    kinds: frozenset[str] | None = None,
    viewer_user_id: UUID | None = None,
) -> TimelinePage:
    """`kinds` limits the item kinds (the timeline's filter chips, #40); None: all."""
    items = (
        [
            i
            for i in await _history(conn, entity, org_id, entity_id)
            if before is None or i.key < before
        ]
        if kinds is None or "history" in kinds
        else []
    )
    query = SourceQuery(
        conn, org_id, entity.entity_type, entity_id, before, limit + 1, viewer_user_id
    )
    for kind, loader in SOURCES.items():
        if kinds is not None and kind not in kinds:
            continue
        for item in await loader(query):
            if item.kind != kind:
                item = TimelineItem(**{**item.__dict__, "kind": kind})
            if before is None or item.key < before:
                items.append(item)
    items.sort(key=lambda item: item.key, reverse=True)
    page = items[:limit]
    more = len(items) > limit
    return TimelinePage(items=page, next_cursor=encode_cursor(page[-1].key) if more else None)


async def resolve_users(
    conn: Connection, org_id: UUID, user_ids: set[UUID]
) -> dict[UUID, dict[str, Any]]:
    """`{user_id: {"name", "inactive", "unknown"}}`. Inactive: the user is deactivated or
    has no active membership here. Unknown: the user no longer exists (erased)."""
    if not user_ids:
        return {}
    ids = list(user_ids)
    cur = await conn.execute(
        "select id, display_name, is_active from users where id = any(%s)", (ids,)
    )
    users = {row["id"]: row for row in await cur.fetchall()}
    cur = await conn.execute(
        "select user_id, status from memberships where organization_id = %s and user_id = any(%s)",
        (org_id, ids),
    )
    memberships = {row["user_id"]: row["status"] for row in await cur.fetchall()}
    result: dict[UUID, dict[str, Any]] = {}
    for user_id in ids:
        user = users.get(user_id)
        if user is None:
            result[user_id] = {"name": None, "inactive": True, "unknown": True}
            continue
        active = user["is_active"] and memberships.get(user_id) == "active"
        result[user_id] = {"name": user["display_name"], "inactive": not active, "unknown": False}
    return result


# Tables whose seeded rows carry a `system_key` (#134): the frontend shows such a name
# as `systemValues.<system_key>`, in the reader's language.
SYSTEM_KEYED_TABLES = frozenset({"pipelines", "pipeline_stages"})


async def resolve_records(
    conn: Connection, org_id: UUID, ids_by_type: dict[str, set[UUID]]
) -> dict[UUID, dict[str, Any]]:
    """`{record_id: {"name", "entity_type", "deleted", "system_key"}}` for relation fields'
    values. A record that no longer exists in this organization is left out (shown as
    stored)."""
    from crm.entities.registry import REGISTRY

    result: dict[UUID, dict[str, Any]] = {}
    for entity_type, ids in ids_by_type.items():
        if not ids or entity_type not in REGISTRY:
            continue
        target = REGISTRY.get(entity_type)
        deleted = sql.SQL("deleted_at is not null") if target.soft_deletable else sql.SQL("false")
        system_key = sql.SQL("system_key" if target.table in SYSTEM_KEYED_TABLES else "null::text")
        # display_sql is registry code (a constant), never user input.
        cur = await conn.execute(
            sql.SQL(
                "select id, ({display}) as name, {deleted} as deleted,"
                " {system_key} as system_key from {table}"
                " where organization_id = %s and id = any(%s)"
            ).format(
                display=sql.SQL(target.display_sql),  # type: ignore[arg-type]
                deleted=deleted,
                system_key=system_key,
                table=sql.Identifier(target.table),
            ),
            (org_id, list(ids)),
        )
        for row in await cur.fetchall():
            result[row["id"]] = {
                "name": row["name"],
                "entity_type": entity_type,
                "deleted": row["deleted"],
                "system_key": row["system_key"],
            }
    return result
