"""Notifications (#96): create, list, count and mark read; a member's preferences.

Everything here is in-app. Nothing in this package sends email, SMS or push (R1), and
tests/unit/notifications/test_no_mail_import.py keeps it from importing the mail package.

Every statement names `organization_id` on top of row-level security, and every read is
the caller's own: `recipient_user_id` is always the member asking.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Any
from uuid import UUID

from psycopg import sql
from psycopg.types.json import Jsonb

from crm.audit.query import decode_cursor, encode_cursor
from crm.entities.registry import REGISTRY
from crm.follow_ups import queue
from crm.kunder.tasks import local_today, open_tasks_of_org
from crm.notifications.types import ENTITY_KINDS, TYPES, NotificationType, check_link_path
from crm.tenant.context import OrgContext
from crm.tenant.tx import Connection

PAGE_SIZE = 20


@dataclass(frozen=True)
class NewNotification:
    recipient_user_id: UUID
    type: NotificationType
    link_path: str
    # Counts only: names are read when the notification is shown.
    params: Mapping[str, int] = field(default_factory=dict)
    entity: tuple[str, UUID] | None = None
    actor_user_id: UUID | None = None
    dedupe_key: str | None = None


_INSERT = """
insert into notifications (organization_id, recipient_user_id, type, params, link_path,
                           entity_type, entity_id, actor_user_id, dedupe_key,
                           created_by_user_id, updated_by_user_id)
select %(org)s, %(recipient)s, %(type)s, %(params)s, %(link)s, %(entity_type)s,
       %(entity_id)s, %(actor)s, %(dedupe)s, %(actor)s, %(actor)s
 where exists (select 1 from memberships m
                where m.organization_id = %(org)s and m.user_id = %(recipient)s
                  and m.status = 'active')
   and not exists (select 1 from notification_preferences p
                    where p.organization_id = %(org)s and p.user_id = %(recipient)s
                      and p.type = %(type)s and not p.enabled and p.deleted_at is null)
on conflict (organization_id, recipient_user_id, dedupe_key) do nothing
returning id
"""


async def notify(conn: Connection, org_id: UUID, new: NewNotification) -> UUID | None:
    """Create one notification in the caller's transaction, or nothing when the recipient
    is the actor, is not an active member, has turned the type off, or already has the
    notification with this `dedupe_key`. Returns the new id."""
    if new.type not in TYPES:
        raise ValueError(f"unknown notification type {new.type!r}")
    if new.actor_user_id is not None and new.actor_user_id == new.recipient_user_id:
        return None
    if new.entity is not None and new.entity[0] not in ENTITY_KINDS:
        raise ValueError(f"unknown entity type {new.entity[0]!r}")
    if any(not isinstance(v, int) or isinstance(v, bool) for v in new.params.values()):
        raise ValueError("notification params are counts")
    cur = await conn.execute(
        _INSERT,
        {
            "org": org_id,
            "recipient": new.recipient_user_id,
            "type": new.type,
            "params": Jsonb(dict(new.params)),
            "link": check_link_path(new.link_path),
            "entity_type": new.entity[0] if new.entity else None,
            "entity_id": new.entity[1] if new.entity else None,
            "actor": new.actor_user_id,
            "dedupe": new.dedupe_key,
        },
    )
    row = await cur.fetchone()
    return row["id"] if row else None


# --- reading -------------------------------------------------------------------------------

# The caller's own notifications; the actor's name is read now.
_SELECT = """
select n.id, n.type, n.params, n.link_path, n.entity_type, n.entity_id, n.read_at,
       n.created_at, u.display_name as actor_name
  from notifications n
  left join users u on u.id = n.actor_user_id
 where n.organization_id = %(org)s and n.recipient_user_id = %(me)s and n.deleted_at is null
"""
_LIST = (
    _SELECT
    + """   and (%(at)s::timestamptz is null or (n.created_at, n.id) < (%(at)s, %(id)s::uuid))
 order by n.created_at desc, n.id desc
 limit %(limit)s
"""
)
_ONE = _SELECT + "   and n.id = %(id)s"


# Companies and contacts merged into another (#62) are soft-deleted with merged_into_id set.
# Their record page redirects to the survivor, so the link still works: not "deleted".
_MERGEABLE = frozenset({"company", "person"})


async def _entity_names(
    conn: Connection, org_id: UUID, refs: Sequence[tuple[str, UUID]]
) -> dict[tuple[str, UUID], tuple[str | None, bool]]:
    """(name, deleted) per record, read now: a renamed record shows its new name, a deleted
    or erased one is reported deleted, and a merged one keeps its name and its link."""
    by_type: dict[str, set[UUID]] = {}
    for entity_type, entity_id in refs:
        by_type.setdefault(entity_type, set()).add(entity_id)
    found: dict[tuple[str, UUID], tuple[str | None, bool]] = {}
    for entity_type, ids in by_type.items():
        entity = REGISTRY.get(entity_type)
        table = sql.Identifier(entity.table)
        merged = (
            sql.SQL(" and {t}.merged_into_id is null").format(t=table)
            if entity_type in _MERGEABLE
            else sql.SQL("")
        )
        query = sql.SQL(
            "select {t}.id, {name} as name, ({t}.deleted_at is not null{merged}) as deleted"
            " from {t} where {t}.organization_id = %s and {t}.id = any(%s)"
        ).format(t=table, name=sql.SQL(entity.display_sql), merged=merged)
        cur = await conn.execute(query, (org_id, list(ids)))
        for row in await cur.fetchall():
            found[(entity_type, row["id"])] = (row["name"], row["deleted"])
    return found


def _out(
    row: Mapping[str, Any], names: Mapping[tuple[str, UUID], tuple[str | None, bool]]
) -> dict[str, Any]:
    ref = (row["entity_type"], row["entity_id"]) if row["entity_type"] else None
    name, deleted = names.get(ref, (None, True)) if ref else (None, False)
    return {
        "id": str(row["id"]),
        "type": row["type"],
        "params": row["params"],
        "link_path": row["link_path"],
        "entity_type": row["entity_type"],
        "entity_id": str(row["entity_id"]) if row["entity_id"] else None,
        "entity_name": None if deleted else name,
        "entity_deleted": deleted,
        "actor_name": row["actor_name"],
        "read_at": row["read_at"].isoformat() if row["read_at"] else None,
        "created_at": row["created_at"].isoformat(),
    }


async def list_notifications(
    conn: Connection, ctx: OrgContext, cursor: str | None = None, limit: int = PAGE_SIZE
) -> dict[str, Any]:
    """The caller's notifications here, newest first. Raises ValueError for a bad cursor."""
    at, row_id = decode_cursor(cursor) if cursor else (None, None)
    cur = await conn.execute(
        _LIST,
        {"org": ctx.org.id, "me": ctx.user.id, "at": at, "id": row_id, "limit": limit + 1},
    )
    rows = await cur.fetchall()
    page, more = rows[:limit], len(rows) > limit
    refs = [(r["entity_type"], r["entity_id"]) for r in page if r["entity_type"]]
    names = await _entity_names(conn, ctx.org.id, refs)
    return {
        "notifications": [_out(r, names) for r in page],
        "next_cursor": encode_cursor(page[-1]["created_at"], page[-1]["id"]) if more else None,
    }


async def tasks_due(conn: Connection, org_id: UUID, user_id: UUID, today: date) -> int:
    """The member's open tasks due today or earlier: Mina uppgifter's Försenade + Idag."""
    return len(
        await open_tasks_of_org(conn, org_id, assignee_user_id=user_id, due_on_or_before=today)
    )


async def summary(conn: Connection, ctx: OrgContext) -> dict[str, Any]:
    """The unread count and the sidebar badges: the caller's overdue + today follow-ups (as
    their queue counts them) and tasks."""
    cur = await conn.execute(
        "select count(*) as unread from notifications where organization_id = %s"
        " and recipient_user_id = %s and read_at is null and deleted_at is null",
        (ctx.org.id, ctx.user.id),
    )
    row = await cur.fetchone()
    unread = row["unread"] if row else 0
    # The organization's local date, as Mina uppgifter and the queue use it.
    today = local_today(ctx)
    follow_ups = await queue.due_counts(conn, ctx.org.id, ctx.user.id, today)
    return {
        "unread": unread,
        "badges": {
            "follow_ups": follow_ups.total,
            "tasks": await tasks_due(conn, ctx.org.id, ctx.user.id, today),
        },
    }


# --- marking read --------------------------------------------------------------------------


async def mark_read(
    conn: Connection, ctx: OrgContext, notification_id: UUID
) -> dict[str, Any] | None:
    """Mark one of the caller's notifications read (already read: nothing changes). None if
    it is not theirs, or not in this organization."""
    params = {"org": ctx.org.id, "me": ctx.user.id, "id": notification_id}
    await conn.execute(
        "update notifications set read_at = now(), updated_by_user_id = %(me)s"
        " where organization_id = %(org)s and id = %(id)s and recipient_user_id = %(me)s"
        " and deleted_at is null and read_at is null",
        params,
    )
    cur = await conn.execute(_ONE, params)
    row = await cur.fetchone()
    if row is None:
        return None
    ref = [(row["entity_type"], row["entity_id"])] if row["entity_type"] else []
    return _out(row, await _entity_names(conn, ctx.org.id, ref))


async def mark_all_read(conn: Connection, ctx: OrgContext) -> int:
    cur = await conn.execute(
        "update notifications set read_at = now(), updated_by_user_id = %(me)s"
        " where organization_id = %(org)s and recipient_user_id = %(me)s"
        " and read_at is null and deleted_at is null",
        {"org": ctx.org.id, "me": ctx.user.id},
    )
    return cur.rowcount


# --- preferences ---------------------------------------------------------------------------


async def get_preferences(conn: Connection, ctx: OrgContext) -> dict[str, Any]:
    """Every type, in order; a type without a row is on."""
    cur = await conn.execute(
        "select type, enabled from notification_preferences"
        " where organization_id = %s and user_id = %s and deleted_at is null",
        (ctx.org.id, ctx.user.id),
    )
    stored = {row["type"]: row["enabled"] for row in await cur.fetchall()}
    return {"preferences": [{"type": t, "enabled": stored.get(t, True)} for t in TYPES]}


async def set_preferences(
    conn: Connection, ctx: OrgContext, choices: Mapping[str, bool]
) -> dict[str, Any]:
    """Store the caller's choices. An unchanged value writes nothing, so the history shows
    only real changes (old → new per type)."""
    for type_, enabled in choices.items():
        if type_ not in TYPES:
            raise ValueError(f"unknown notification type {type_!r}")
        await conn.execute(
            "insert into notification_preferences (organization_id, user_id, type, enabled,"
            " created_by_user_id, updated_by_user_id)"
            " select %(org)s, %(me)s, %(type)s, %(enabled)s, %(me)s, %(me)s"
            # A new row only to turn a type off: on is the default.
            "  where not %(enabled)s or exists (select 1 from notification_preferences p"
            "   where p.organization_id = %(org)s and p.user_id = %(me)s and p.type = %(type)s)"
            " on conflict (organization_id, user_id, type) do update"
            " set enabled = excluded.enabled, updated_by_user_id = excluded.updated_by_user_id,"
            " deleted_at = null, deleted_by_user_id = null"
            " where notification_preferences.enabled is distinct from excluded.enabled"
            " or notification_preferences.deleted_at is not null",
            {"org": ctx.org.id, "me": ctx.user.id, "type": type_, "enabled": enabled},
        )
    return await get_preferences(conn, ctx)
