"""The webhook outbox (#137): every committed change to a company, person, deal or quote
becomes one event per subscribed endpoint, written in the **same transaction** as the
change.

`flush()` runs at the end of every organization transaction (`crm.tenant.tx._tx`), after
the request's work and before the commit. It reads the field history this transaction
wrote (`record_events` with `tx_id = txid_current()`, #18), so there is never a change
without an event or an event without a change: a rolled-back transaction takes both with
it. Organizations without an active endpoint pay one indexed lookup.

One event per record and action in the transaction:

    company.created / updated / deleted / restored     (person., deal., quote. alike)
    deal.stage_changed                                   besides deal.updated

The payload (signed byte for byte by the dispatcher):

    {"id": "evt_…", "type": "deal.stage_changed", "occurred_at": "…",
     "organization_id": "…", "actor": {"type": "user", "name": "Åsa Öberg"},
     "data": {"object": {…the /api/v1 representation…},
              "changes": {"stage_id": {"before": "…", "after": "…"}}}}

`changes` holds the field history's before and after, exactly as GET /api/v1/…/history
shows them; `object` is the record as the public API (#135) serializes it. Neither ever
holds email bodies, mailbox content, tokens or secrets: the history excludes secret
columns and the API models have no such fields. An erasure (`erased`) sends nothing.
"""

import uuid
from collections import defaultdict
from datetime import datetime
from types import SimpleNamespace
from typing import Any
from uuid import UUID

from psycopg import sql
from psycopg.types.json import Jsonb

from crm.tenant.tx import Connection

# Record types that send events, and their actions.
ENTITY_TYPES = ("company", "person", "deal", "quote")
ACTIONS = ("created", "updated", "deleted", "restored")
STAGE_CHANGED = "deal.stage_changed"
EVENT_TYPES: tuple[str, ...] = (
    *(f"{entity}.{action}" for entity in ENTITY_TYPES for action in ACTIONS),
    STAGE_CHANGED,
)
PING = "ping"

_ACTOR_TYPES = {"integration": "api", "support": "user"}
_SYSTEM_NAMES = {"system": "System", "import": "Import"}


def event_id() -> str:
    return f"evt_{uuid.uuid4().hex}"


def event_uuid(value: str) -> UUID:
    return UUID(value.removeprefix("evt_"))


async def _endpoints(conn: Connection, org_id: UUID) -> list[dict[str, Any]]:
    cur = await conn.execute(
        "select id, event_types from webhook_endpoints where organization_id = %s"
        " and is_active and deleted_at is null",
        (org_id,),
    )
    return [dict(row) for row in await cur.fetchall()]


async def _changes(conn: Connection, org_id: UUID) -> list[dict[str, Any]]:
    cur = await conn.execute(
        "select e.*, u.display_name as actor_name from record_events e"
        " left join users u on u.id = e.actor_user_id"
        " where e.organization_id = %s and e.tx_id = txid_current()"
        " and e.entity_type = any(%s) and e.action = any(%s)"
        " order by e.occurred_at, e.id",
        (org_id, list(ENTITY_TYPES), list(ACTIONS)),
    )
    return [dict(row) for row in await cur.fetchall()]


def _actor(row: dict[str, Any]) -> dict[str, Any]:
    kind = row["actor_type"]
    name = row.get("actor_name")
    if kind == "integration":
        detail = row.get("source_detail") or {}
        name = f"API: {detail['api_key_name']}" if detail.get("api_key_name") else "API"
    elif kind in _SYSTEM_NAMES:
        name = _SYSTEM_NAMES[kind]
    return {"type": _ACTOR_TYPES.get(kind, kind), "name": name}


async def _object(
    conn: Connection, org_id: UUID, entity_type: str, entity_id: UUID
) -> dict[str, Any] | None:
    # Imported here: the public API package pulls in the whole app (and the worker queue),
    # which imports this module through crm.tenant.tx.
    from crm.public_api.resources import RESOURCES

    resource = next(r for r in RESOURCES if r.entity_type == entity_type)
    cur = await conn.execute(
        sql.SQL("select * from {} where organization_id = %s and id = %s").format(
            sql.Identifier(resource.table)
        ),
        (org_id, entity_id),
    )
    row = await cur.fetchone()
    if row is None:
        return None
    ctx = SimpleNamespace(org=SimpleNamespace(id=org_id))
    [presented] = await resource.present(conn, ctx, [row])
    model = resource.serialize(row, presented)
    return model.model_dump(mode="json")  # type: ignore[no-any-return]


def _iso(value: datetime) -> str:
    return value.isoformat()


async def build_events(conn: Connection, org_id: UUID) -> list[dict[str, Any]]:
    """The events of this transaction's changes, oldest first."""
    rows = await _changes(conn, org_id)
    grouped: dict[tuple[str, UUID, str], list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        grouped[(row["entity_type"], row["entity_id"], row["action"])].append(row)
    events: list[dict[str, Any]] = []
    for (entity_type, entity_id, action), changes in grouped.items():
        first = changes[0]
        data_changes = {
            c["field"]: {"before": c["old_value"], "after": c["new_value"]}
            for c in changes
            if action == "updated" and c["field"]
        }
        obj = await _object(conn, org_id, entity_type, entity_id)
        types = [f"{entity_type}.{action}"]
        if entity_type == "deal" and action == "updated" and "stage_id" in data_changes:
            types.append(STAGE_CHANGED)
        for event_type in types:
            events.append(
                {
                    "entity_type": entity_type,
                    "entity_id": entity_id,
                    "payload": {
                        "id": event_id(),
                        "type": event_type,
                        "occurred_at": _iso(first["occurred_at"]),
                        "organization_id": str(org_id),
                        "actor": _actor(first),
                        "data": {"object": obj, "changes": data_changes},
                    },
                }
            )
    return events


async def enqueue(
    conn: Connection,
    org_id: UUID,
    endpoint_id: UUID,
    payload: dict[str, Any],
    *,
    entity_type: str | None = None,
    entity_id: UUID | None = None,
) -> UUID:
    cur = await conn.execute(
        "insert into webhook_deliveries (organization_id, endpoint_id, event_id, event_type,"
        " entity_type, entity_id, payload, next_attempt_at)"
        " values (%s, %s, %s, %s, %s, %s, %s, now()) returning id",
        (
            org_id,
            endpoint_id,
            event_uuid(payload["id"]),
            payload["type"],
            entity_type,
            entity_id,
            Jsonb(payload),
        ),
    )
    row = await cur.fetchone()
    assert row is not None  # noqa: S101 - insert ... returning
    return UUID(str(row["id"]))


async def flush(conn: Connection, org_id: UUID) -> int:
    """Write this transaction's events for the organization's subscribed endpoints;
    returns how many deliveries were queued."""
    endpoints = await _endpoints(conn, org_id)
    if not endpoints:
        return 0
    queued = 0
    for event in await build_events(conn, org_id):
        for endpoint in endpoints:
            if event["payload"]["type"] in endpoint["event_types"]:
                await enqueue(
                    conn,
                    org_id,
                    endpoint["id"],
                    event["payload"],
                    entity_type=event["entity_type"],
                    entity_id=event["entity_id"],
                )
                queued += 1
    return queued
