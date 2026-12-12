"""Reading an organization's audit log for the Granskningslogg (#27).

One query over `audit_log` and, with "Visa även poständringar", `record_events` grouped
into one row per saved change set (same transaction, record and actor). Newest first,
cursor `(occurred_at, id)`. Every filter combines with AND; the action filter applies to
audit rows (record changes have no audit action). Platform rows (`organization_id is
null`) never appear: the query filters on the organization explicitly and RLS does too.

Dates are whole days in the organization's time zone, inclusive on both ends.
"""

import base64
import binascii
import json
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from psycopg import sql

from crm.entities.registry import REGISTRY
from crm.tenant.tx import Connection
from crm.timeline.service import resolve_users

PAGE_SIZE = 50
EXPORT_MAX_ROWS = 20_000
REQUEST_ACTION = "http.request"
# Within one save, the most telling action names the row.
_RECORD_ACTION_ORDER = ("erased", "created", "deleted", "restored", "updated")


class InvalidCursor(ValueError):
    pass


@dataclass(frozen=True)
class AuditFilter:
    date_from: date | None = None
    date_to: date | None = None
    actor: UUID | None = None
    actions: tuple[str, ...] = ()
    include_requests: bool = False
    include_record_events: bool = False

    def as_metadata(self) -> dict[str, Any]:
        """The filter as stored in `audit.exported` (ids and codes only)."""
        return {
            "from": self.date_from.isoformat() if self.date_from else None,
            "to": self.date_to.isoformat() if self.date_to else None,
            "actor": str(self.actor) if self.actor else None,
            "actions": list(self.actions),
            "include_requests": self.include_requests,
            "include_record_events": self.include_record_events,
        }


def day_bounds(
    date_from: date | None, date_to: date | None, time_zone: str
) -> tuple[datetime | None, datetime | None]:
    """[start of `date_from`, start of the day after `date_to`) in the time zone, as
    aware datetimes (Postgres compares them in UTC)."""
    zone = ZoneInfo(time_zone)
    start = datetime.combine(date_from, time.min, zone) if date_from else None
    end = datetime.combine(date_to + timedelta(days=1), time.min, zone) if date_to else None
    return start, end


def encode_cursor(occurred_at: datetime, row_id: UUID) -> str:
    raw = json.dumps([occurred_at.isoformat(), str(row_id)]).encode()
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def decode_cursor(cursor: str) -> tuple[datetime, UUID]:
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))
        stamp, row_id = json.loads(raw)
        parsed = datetime.fromisoformat(stamp)
        if parsed.tzinfo is None:
            raise ValueError("naive")
        return parsed, UUID(row_id)
    except (binascii.Error, ValueError, TypeError):
        raise InvalidCursor(cursor) from None


@dataclass
class AuditRow:
    kind: str  # "audit" | "record"
    id: UUID
    occurred_at: datetime
    actor_type: str
    actor_user_id: UUID | None
    action: str
    target_type: str | None
    target_id: UUID | None
    http_method: str | None = None
    route: str | None = None
    status_code: int | None = None
    outcome: str = "success"
    metadata: dict[str, Any] = field(default_factory=dict)
    # Record rows: the changed fields of the change set.
    fields: list[str] = field(default_factory=list)


_AUDIT_SQL = """
select 'audit' as kind, id, occurred_at, actor_type, actor_user_id, action, target_type,
       target_id, http_method, route, status_code, outcome, metadata,
       array[]::text[] as fields
from audit_log
where organization_id = %(org)s and {conditions}
"""

_ACTION_RANK = sql.SQL(
    "case action "
    + " ".join(f"when '{a}' then {i}" for i, a in enumerate(_RECORD_ACTION_ORDER))
    + " else 99 end"
)

# The rows of one change set share the transaction's start time (default now()), so
# filtering rows by date and cursor time before grouping cuts groups whole.
_RECORD_SQL = """
select 'record' as kind, (array_agg(id order by id))[1] as id, max(occurred_at) as occurred_at,
       (array_agg(actor_type))[1] as actor_type, actor_user_id,
       (array_agg(action order by {rank}, id))[1] as action,
       entity_type as target_type, entity_id as target_id,
       null::text as http_method, null::text as route, null::int as status_code,
       'success'::text as outcome,
       -- A public API write (#136): the key's name, for the actor "API: <name>".
       case when (array_agg(actor_type))[1] = 'integration'
            then jsonb_build_object('api_key', jsonb_build_object(
                'name', (array_agg(source_detail ->> 'api_key_name'))[1]))
            else '{{}}'::jsonb end as metadata,
       coalesce(
           array_agg(distinct field) filter (where field is not null), array[]::text[]
       ) as fields
from record_events
where organization_id = %(org)s and {conditions}
group by tx_id, entity_type, entity_id, actor_user_id
"""


def _build_query(
    org_id: UUID,
    time_zone: str,
    flt: AuditFilter,
    cursor: tuple[datetime, UUID] | None,
    limit: int,
) -> tuple[sql.Composable, dict[str, Any]]:
    start, end = day_bounds(flt.date_from, flt.date_to, time_zone)
    params: dict[str, Any] = {"org": org_id, "limit": limit}
    common: list[sql.Composable] = [sql.SQL("true")]
    if start is not None:
        common.append(sql.SQL("occurred_at >= %(start)s"))
        params["start"] = start
    if end is not None:
        common.append(sql.SQL("occurred_at < %(end)s"))
        params["end"] = end
    if flt.actor is not None:
        common.append(sql.SQL("actor_user_id = %(actor)s"))
        params["actor"] = flt.actor
    if cursor is not None:
        params["cursor_at"], params["cursor_id"] = cursor

    audit = list(common)
    if flt.actions:
        audit.append(sql.SQL("action = any(%(actions)s)"))
        params["actions"] = list(flt.actions)
    if not flt.include_requests:
        audit.append(sql.SQL("action <> %(request_action)s"))
        params["request_action"] = REQUEST_ACTION
    if cursor is not None:
        audit.append(sql.SQL("(occurred_at, id) < (%(cursor_at)s, %(cursor_id)s)"))
    parts = [sql.SQL(_AUDIT_SQL).format(conditions=sql.SQL(" and ").join(audit))]

    if flt.include_record_events:
        record = list(common)
        if cursor is not None:
            record.append(sql.SQL("occurred_at <= %(cursor_at)s"))
        parts.append(
            sql.SQL(_RECORD_SQL).format(rank=_ACTION_RANK, conditions=sql.SQL(" and ").join(record))
        )

    outer = sql.SQL("true")
    if cursor is not None:
        outer = sql.SQL("(u.occurred_at, u.id) < (%(cursor_at)s, %(cursor_id)s)")
    query = sql.SQL(
        "select * from ({union}) u where {outer} order by u.occurred_at desc, u.id desc"
        " limit %(limit)s"
    ).format(union=sql.SQL(" union all ").join(parts), outer=outer)
    return query, params


async def load_rows(
    conn: Connection,
    org_id: UUID,
    time_zone: str,
    flt: AuditFilter,
    *,
    cursor: tuple[datetime, UUID] | None = None,
    limit: int = PAGE_SIZE,
) -> list[AuditRow]:
    """Up to `limit` rows, newest first."""
    query, params = _build_query(org_id, time_zone, flt, cursor, limit)
    cur = await conn.execute(query, params)
    return [
        AuditRow(
            kind=row["kind"],
            id=row["id"],
            occurred_at=row["occurred_at"],
            actor_type=row["actor_type"],
            actor_user_id=row["actor_user_id"],
            action=row["action"],
            target_type=row["target_type"],
            target_id=row["target_id"],
            http_method=row["http_method"],
            route=row["route"],
            status_code=row["status_code"],
            outcome=row["outcome"],
            metadata=row["metadata"] or {},
            fields=sorted(row["fields"] or []),
        )
        for row in await cur.fetchall()
    ]


async def resolve_targets(
    conn: Connection, org_id: UUID, org_slug: str, rows: list[AuditRow]
) -> dict[tuple[str, UUID], dict[str, Any]]:
    """`{(type, id): {"name", "state", "href"}}` for targets of registered entity types.
    state: "exists", "deleted" (in the Papperskorg) or "missing" (gone). Unregistered
    target types are left out (the row shows the raw type)."""
    wanted: dict[str, set[UUID]] = {}
    for row in rows:
        if row.target_type and row.target_id and row.target_type in REGISTRY:
            wanted.setdefault(row.target_type, set()).add(row.target_id)

    result: dict[tuple[str, UUID], dict[str, Any]] = {}
    for entity_type, ids in wanted.items():
        entity = REGISTRY.get(entity_type)
        deleted = sql.SQL("deleted_at is not null") if entity.soft_deletable else sql.SQL("false")
        org_column = (
            sql.SQL("id") if entity.table == "organizations" else sql.SQL("organization_id")
        )
        query = sql.SQL(
            "select id, ({display})::text as name, {deleted} as deleted from {table}"
            " where {org_column} = %s and id = any(%s)"
        ).format(
            display=sql.SQL(entity.display_sql),
            deleted=deleted,
            table=sql.Identifier(entity.table),
            org_column=org_column,
        )
        cur = await conn.execute(query, (org_id, list(ids)))
        found = {row["id"]: row for row in await cur.fetchall()}
        for target_id in ids:
            row = found.get(target_id)
            if row is None:
                result[(entity_type, target_id)] = {"name": None, "state": "missing", "href": None}
                continue
            state = "deleted" if row["deleted"] else "exists"
            href = (
                entity.href_template.format(org_slug=org_slug, id=target_id)
                if state == "exists"
                else None
            )
            result[(entity_type, target_id)] = {"name": row["name"], "state": state, "href": href}
    return result


async def resolve_actors(
    conn: Connection, org_id: UUID, rows: list[AuditRow]
) -> dict[UUID, dict[str, Any]]:
    return await resolve_users(conn, org_id, {r.actor_user_id for r in rows if r.actor_user_id})


def integration_name(actor_type: str, metadata: dict[str, Any] | None) -> str | None:
    """The API key's name for an integration actor (#136); the frontend shows
    "API: <name>". None for everyone else."""
    if actor_type != "integration":
        return None
    key = (metadata or {}).get("api_key") or {}
    name = key.get("name") if isinstance(key, dict) else None
    return str(name) if name else None


def actor_json(row: AuditRow, users: dict[UUID, dict[str, Any]]) -> dict[str, Any]:
    """type, name, and the flags the frontend turns into "(inaktiv)", "System" and
    "Tidigare medlem"."""
    user = users.get(row.actor_user_id) if row.actor_user_id else None
    return {
        "type": row.actor_type,
        "user_id": str(row.actor_user_id) if row.actor_user_id else None,
        "name": user["name"] if user else integration_name(row.actor_type, row.metadata),
        "inactive": bool(user and user["inactive"]),
        "unknown": bool(row.actor_type == "user" and (user is None or user["unknown"])),
    }


def target_json(
    row: AuditRow, targets: dict[tuple[str, UUID], dict[str, Any]]
) -> dict[str, Any] | None:
    if not row.target_type:
        return None
    entity = REGISTRY.get(row.target_type) if row.target_type in REGISTRY else None
    info = targets.get((row.target_type, row.target_id)) if row.target_id else None
    return {
        "type": row.target_type,
        "id": str(row.target_id) if row.target_id else None,
        "label_key": entity.label_key if entity else None,
        "name": info["name"] if info else None,
        "state": info["state"] if info else "unknown",
        "href": info["href"] if info else None,
    }


def item_json(
    row: AuditRow,
    users: dict[UUID, dict[str, Any]],
    targets: dict[tuple[str, UUID], dict[str, Any]],
) -> dict[str, Any]:
    item: dict[str, Any] = {
        "kind": row.kind,
        "id": str(row.id),
        "occurred_at": row.occurred_at.isoformat(),
        "actor": actor_json(row, users),
        "action": row.action,
        "target": target_json(row, targets),
        "outcome": row.outcome,
        "metadata": row.metadata,
    }
    if row.action == REQUEST_ACTION:
        item["request"] = {
            "method": row.http_method,
            "route": row.route,
            "status_code": row.status_code,
        }
    if row.kind == "record":
        entity = REGISTRY.get(row.target_type) if row.target_type in REGISTRY else None
        item["fields"] = [
            {
                "field": name,
                "label_key": spec.label_key if (spec := entity.field_spec(name)) else None,
            }
            if entity
            else {"field": name, "label_key": None}
            for name in row.fields
        ]
    return item
