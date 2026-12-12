"""What the public API can read (#135) and how: the resources, their keyset pagination
and their field history. Rows are presented by the domain services' own `present`
functions (crm.kunder.*) and then mapped to the public models in
crm.public_api.serializers.

Every query names the key's organization explicitly (`organization_id = %(org)s`) and runs
in `integration_tx`, under row-level security: two layers, as everywhere else (R3).

Pagination is a keyset over `(updated_at, id)`, oldest first, so a client can sync with
`updated_since` and follow `next_cursor` without missing a row that changes meanwhile
(a changed row moves to the end and is read again). The cursor is opaque to clients.
"""

import base64
import binascii
import json
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from psycopg import sql
from pydantic import BaseModel

from crm.core.errors import ApiError
from crm.kunder import companies, deals, notes, people, quotes, tasks
from crm.public_api import serializers
from crm.tenant.tx import Connection

DEFAULT_LIMIT = 50
MAX_LIMIT = 100

Presenter = Callable[[Connection, Any, Sequence[Mapping[str, Any]]], Awaitable[list[dict]]]
Serializer = Callable[[Mapping[str, Any], Mapping[str, Any]], BaseModel]


@dataclass(frozen=True)
class Resource:
    """One readable resource: `/api/v1/<name>`."""

    name: str
    table: str
    # record_events.entity_type of its field history.
    entity_type: str
    model: type[BaseModel]
    present: Presenter
    serialize: Serializer
    # Singular, for operation ids and summaries ("company").
    singular: str


RESOURCES: tuple[Resource, ...] = tuple(
    Resource(name, table, entity, model, present, serialize, entity)
    for name, table, entity, model, present, serialize in (
        ("companies", "companies", "company", serializers.Company, companies.present,
         serializers.company_out),
        ("people", "people", "person", serializers.Person, people.present,
         serializers.person_out),
        ("deals", "deals", "deal", serializers.Deal, deals.present, serializers.deal_out),
        ("notes", "notes", "note", serializers.Note, notes.present, serializers.note_out),
        ("tasks", "tasks", "task", serializers.Task, tasks.present, serializers.task_out),
        ("quotes", "quotes", "quote", serializers.Quote, quotes.present,
         serializers.quote_out),
    )
)  # fmt: skip


# --- cursors ----------------------------------------------------------------------------


def encode_cursor(at: datetime, row_id: UUID) -> str:
    raw = json.dumps([at.isoformat(), str(row_id)], separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_cursor(cursor: str) -> tuple[datetime, UUID]:
    """422 `invalid_cursor` for anything this API did not hand out."""
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        at, row_id = json.loads(base64.urlsafe_b64decode(padded.encode()))
        parsed = datetime.fromisoformat(at)
        if parsed.tzinfo is None:
            raise ValueError("naive timestamp")
        return parsed, UUID(row_id)
    except (ValueError, TypeError, binascii.Error, UnicodeDecodeError):
        raise ApiError(422, "invalid_cursor") from None


def aware(value: datetime | None) -> datetime | None:
    """A timestamp without a zone is read as UTC."""
    if value is None or value.tzinfo is not None:
        return value
    return value.replace(tzinfo=UTC)


# --- reads ------------------------------------------------------------------------------


async def _present(
    conn: Connection, ctx: Any, resource: Resource, rows: Sequence[Mapping[str, Any]]
) -> list[BaseModel]:
    if not rows:
        return []
    presented = await resource.present(conn, ctx, rows)
    return [resource.serialize(row, out) for row, out in zip(rows, presented, strict=True)]


async def list_records(
    conn: Connection,
    ctx: Any,
    resource: Resource,
    *,
    limit: int,
    cursor: str | None,
    updated_since: datetime | None,
    include_deleted: bool,
) -> tuple[list[BaseModel], str | None]:
    after = decode_cursor(cursor) if cursor else None
    clauses = [sql.SQL("organization_id = %(org)s")]
    params: dict[str, Any] = {"org": ctx.org.id, "limit": limit + 1}
    if not include_deleted:
        clauses.append(sql.SQL("deleted_at is null"))
    if updated_since is not None:
        clauses.append(sql.SQL("updated_at >= %(since)s"))
        params["since"] = aware(updated_since)
    if after is not None:
        clauses.append(sql.SQL("(updated_at, id) > (%(after_at)s, %(after_id)s)"))
        params["after_at"], params["after_id"] = after
    query = sql.SQL("select * from {} where {} order by updated_at, id limit %(limit)s").format(
        sql.Identifier(resource.table), sql.SQL(" and ").join(clauses)
    )
    cur = await conn.execute(query, params)
    rows = await cur.fetchall()
    more = len(rows) > limit
    rows = rows[:limit]
    next_cursor = encode_cursor(rows[-1]["updated_at"], rows[-1]["id"]) if more else None
    return await _present(conn, ctx, resource, rows), next_cursor


async def _row(
    conn: Connection, ctx: Any, resource: Resource, record_id: UUID, *, include_deleted: bool
) -> Mapping[str, Any]:
    """404 `not_found` for another organization's id, exactly as for an unknown one."""
    query = sql.SQL("select * from {} where organization_id = %s and id = %s").format(
        sql.Identifier(resource.table)
    )
    if not include_deleted:
        query += sql.SQL(" and deleted_at is null")
    cur = await conn.execute(query, (ctx.org.id, record_id))
    row = await cur.fetchone()
    if row is None:
        raise ApiError(404, "not_found")
    return row


async def get_record(
    conn: Connection, ctx: Any, resource: Resource, record_id: UUID, *, include_deleted: bool
) -> BaseModel:
    row = await _row(conn, ctx, resource, record_id, include_deleted=include_deleted)
    [record] = await _present(conn, ctx, resource, [row])
    return record


async def history(
    conn: Connection,
    ctx: Any,
    resource: Resource,
    record_id: UUID,
    *,
    limit: int,
    cursor: str | None,
    include_deleted: bool,
) -> tuple[list[serializers.HistoryEntry], str | None]:
    """The record's field history, oldest first (the record must be readable)."""
    await _row(conn, ctx, resource, record_id, include_deleted=include_deleted)
    after = decode_cursor(cursor) if cursor else None
    cur = await conn.execute(
        "select id, occurred_at, action, field, old_value, new_value, actor_type,"
        " actor_user_id, source, source_detail from record_events"
        " where organization_id = %(org)s and entity_type = %(type)s and entity_id = %(id)s"
        " and (%(after_at)s::timestamptz is null"
        " or (occurred_at, id) > (%(after_at)s, %(after_id)s))"
        " order by occurred_at, id limit %(limit)s",
        {
            "org": ctx.org.id,
            "type": resource.entity_type,
            "id": record_id,
            "after_at": after[0] if after else None,
            "after_id": after[1] if after else None,
            "limit": limit + 1,
        },
    )
    rows = await cur.fetchall()
    more = len(rows) > limit
    rows = rows[:limit]
    actors = list({row["actor_user_id"] for row in rows if row["actor_user_id"]})
    names: dict[Any, str] = {}
    if actors:
        cur = await conn.execute("select id, display_name from users where id = any(%s)", (actors,))
        names = {r["id"]: r["display_name"] for r in await cur.fetchall()}
    next_cursor = encode_cursor(rows[-1]["occurred_at"], rows[-1]["id"]) if more else None
    return [serializers.history_out(row, names) for row in rows], next_cursor
