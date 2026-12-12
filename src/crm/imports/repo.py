"""Import batches, sources and staged rows (#54): plain parameterized SQL.

Every function takes the request's `OrgContext`; `organization_id` always comes from it,
never from client input, and every query filters on it explicitly as well as through
row-level security (R3).

Who may change a batch: its creator or an org admin (`org.settings.update`), and only
while it is `draft` or `planned` (`import_not_editable` otherwise). Other members with the
`import` permission read it. A change to a `planned` batch sends it back to `draft`: the
plan (#59) no longer matches the rows.

Staged rows are inserted with `executemany` (pipelined), not COPY: COPY FROM is refused
on tables with row-level security.

Nothing here logs a cell value; issue codes and counts only.
"""

import base64
import binascii
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

import psycopg
from psycopg.types.json import Jsonb

from crm.audit.service import log_audit
from crm.auth.permissions import can
from crm.core import clock
from crm.core.errors import ApiError
from crm.dedupe import matcher
from crm.imports import limits, staging
from crm.kunder.options import assert_active_option
from crm.tenant.context import OrgContext
from crm.tenant.tx import Connection

EDITABLE = ("draft", "planned")
OPTION_DEFAULTS: dict[str, Any] = {
    "update_policy": "fill_empty",
    "create_missing_companies": True,
    "restore_deleted": True,
    "new_company_lead_source": None,
    "personal_id_columns_acknowledged": [],
}

_BATCH_COLUMNS = (
    "id, created_by_user_id, name, status, options, counts, progress, created_at, updated_at,"
    " last_activity_at, planned_at, committed_at, undone_at, undo_expires_at, data_purged_at,"
    " undone_by_user_id"
)
_SOURCE_COLUMNS = (
    "id, batch_id, position, file_name, sheet_name, file_size_bytes, file_sha256, row_count,"
    " header_row_index, encoding, delimiter, shape, column_mapping, created_at, updated_at"
)
_ROW_COLUMNS = (
    "id, batch_id, source_id, source_row_number, entity_type, group_key, values, issues,"
    " status, planned_action, action_overridden, match_record_id, match_reason,"
    " result_record_id, error_code, committed_at, updated_at"
)


# --- batches ---------------------------------------------------------------------------


def default_name(ctx: OrgContext, now: datetime | None = None) -> str:
    """ "Import 2026-11-30 14:05" in the organization's time zone."""
    zone = ZoneInfo(ctx.org.time_zone or "Europe/Stockholm")
    return f"Import {(now or clock.now()).astimezone(zone):%Y-%m-%d %H:%M}"


async def create_batch(conn: Connection, ctx: OrgContext, name: str | None) -> dict[str, Any]:
    name = " ".join((name or "").split()) or default_name(ctx)
    cur = await conn.execute(
        f"insert into import_batches (organization_id, created_by_user_id, name, options)"  # noqa: S608 - fixed column list
        f" values (%s, %s, %s, %s) returning {_BATCH_COLUMNS}",
        (ctx.org.id, ctx.user.id, name[:200], Jsonb(OPTION_DEFAULTS)),
    )
    row = await cur.fetchone()
    assert row is not None  # noqa: S101 - insert returning
    await log_audit(
        conn, ctx, "import.created", ("import_batch", row["id"]), {"batch_id": str(row["id"])}
    )
    return dict(row)


def encode_cursor(created_at: datetime, batch_id: UUID) -> str:
    return base64.urlsafe_b64encode(f"{created_at.isoformat()}|{batch_id}".encode()).decode()


def decode_cursor(cursor: str) -> tuple[datetime, UUID]:
    try:
        stamp, batch_id = base64.urlsafe_b64decode(cursor.encode()).decode().split("|")
        return datetime.fromisoformat(stamp), UUID(batch_id)
    except (ValueError, binascii.Error):
        raise ApiError(422, "invalid_cursor") from None


async def list_batches(
    conn: Connection, ctx: OrgContext, *, before: str | None, limit: int
) -> tuple[list[dict[str, Any]], str | None]:
    """Newest first, keyset-paged by (created_at, id)."""
    params: list[Any] = [ctx.org.id]
    where = "organization_id = %s"
    if before:
        created_at, batch_id = decode_cursor(before)
        where += " and (created_at, id) < (%s, %s)"
        params += [created_at, batch_id]
    cur = await conn.execute(
        f"select {_BATCH_COLUMNS} from import_batches where {where}"  # noqa: S608 - fixed fragments
        " order by created_at desc, id desc limit %s",
        [*params, limit + 1],
    )
    rows = [dict(row) for row in await cur.fetchall()]
    more = len(rows) > limit
    rows = await with_people(conn, ctx, rows[:limit])
    cursor = encode_cursor(rows[-1]["created_at"], rows[-1]["id"]) if more and rows else None
    return rows, cursor


async def with_people(
    conn: Connection, ctx: OrgContext, batches: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Importhistorik (#61): who imported (and undid) each batch, `former` when they are no
    active member any more ("Tidigare medlem"), and the files (name and sheet)."""
    if not batches:
        return batches
    ids = [b["id"] for b in batches]
    users = {b["created_by_user_id"] for b in batches} | {
        b["undone_by_user_id"] for b in batches if b.get("undone_by_user_id")
    }
    cur = await conn.execute(
        "select u.id, u.display_name, coalesce(m.status = 'active', false) as active"
        " from users u left join memberships m on m.user_id = u.id"
        " and m.organization_id = %s where u.id = any(%s)",
        (ctx.org.id, list(users)),
    )
    people = {
        row["id"]: {"id": str(row["id"]), "name": row["display_name"], "former": not row["active"]}
        for row in await cur.fetchall()
    }
    cur = await conn.execute(
        "select batch_id, file_name, sheet_name from import_sources"
        " where organization_id = %s and batch_id = any(%s) order by batch_id, position",
        (ctx.org.id, ids),
    )
    files: dict[UUID, list[dict[str, Any]]] = {}
    for row in await cur.fetchall():
        files.setdefault(row["batch_id"], []).append(
            {"file_name": row["file_name"], "sheet_name": row["sheet_name"]}
        )
    for batch in batches:
        batch["created_by"] = people.get(batch["created_by_user_id"])
        batch["undone_by"] = people.get(batch.get("undone_by_user_id"))
        batch["files"] = files.get(batch["id"], [])
    return batches


async def batch_row(
    conn: Connection, ctx: OrgContext, batch_id: UUID, *, lock: bool = False
) -> dict[str, Any]:
    """The organization's batch, or 404."""
    query = (
        f"select {_BATCH_COLUMNS} from import_batches"  # noqa: S608 - fixed column list
        " where organization_id = %s and id = %s"
    )
    if lock:
        query += " for update"
    cur = await conn.execute(query, (ctx.org.id, batch_id))
    row = await cur.fetchone()
    if row is None:
        raise ApiError(404, "not_found")
    return dict(row)


def assert_may_manage(ctx: OrgContext, batch: Mapping[str, Any]) -> None:
    """Change, import, resume or undo a batch: its creator or an org admin (403). A creator
    who left the organization is no member any more, so then only admins can (#61)."""
    if batch["created_by_user_id"] != ctx.user.id and not can(ctx, "org.settings.update"):
        raise ApiError(403, "forbidden")


async def editable_batch(conn: Connection, ctx: OrgContext, batch_id: UUID) -> dict[str, Any]:
    """The batch, locked, if the caller may change it now (403 / 409 otherwise)."""
    batch = await batch_row(conn, ctx, batch_id, lock=True)
    assert_may_manage(ctx, batch)
    if batch["status"] not in EDITABLE:
        raise ApiError(409, "import_not_editable", details={"status": batch["status"]})
    return batch


async def touch(conn: Connection, ctx: OrgContext, batch: Mapping[str, Any]) -> None:
    """Activity on the batch: keeps a draft from expiring; a planned batch is a draft again."""
    await conn.execute(
        "update import_batches set last_activity_at = now(),"
        " status = case when status = 'planned' then 'draft' else status end,"
        " planned_at = case when status = 'planned' then null else planned_at end"
        " where organization_id = %s and id = %s",
        (ctx.org.id, batch["id"]),
    )


async def update_batch(
    conn: Connection,
    ctx: OrgContext,
    batch_id: UUID,
    *,
    name: str | None,
    options: Mapping[str, Any] | None,
) -> dict[str, Any]:
    batch = await editable_batch(conn, ctx, batch_id)
    if name is not None:
        name = " ".join(name.split())
        if not name:
            raise ApiError(422, "invalid_field", details={"field": "name", "reason": "required"})
        await conn.execute(
            "update import_batches set name = %s where organization_id = %s and id = %s",
            (name[:200], ctx.org.id, batch_id),
        )
    if options is not None:
        merged = {**OPTION_DEFAULTS, **batch["options"], **options}
        lead_source = (merged.get("new_company_lead_source") or "").strip() or None
        if lead_source is not None and "new_company_lead_source" in options:
            await assert_active_option(conn, ctx.org.id, "company", "lead_source", lead_source)
        merged["new_company_lead_source"] = lead_source
        before = _acknowledged(batch["options"])
        after = _acknowledged(merged)
        source_ids = {str(s["id"]) for s in await list_sources(conn, ctx, batch_id)}
        # "Importera ändå" (#57): only an org admin may let personnummer-like values in.
        if after - before and not can(ctx, "org.settings.update"):
            raise ApiError(403, "forbidden")
        for source_id, column_key in sorted(after - before):
            if source_id not in source_ids:
                raise ApiError(
                    422, "invalid_field", details={"field": "options", "reason": "unknown_source"}
                )
            await log_audit(
                conn,
                ctx,
                "import.personal_id_column_acknowledged",
                ("import_batch", batch_id),
                {"batch_id": str(batch_id), "source_id": source_id, "column_key": column_key},
            )
        await conn.execute(
            "update import_batches set options = %s where organization_id = %s and id = %s",
            (Jsonb(merged), ctx.org.id, batch_id),
        )
    await touch(conn, ctx, batch)
    return await batch_row(conn, ctx, batch_id)


def _acknowledged(options: Mapping[str, Any]) -> set[tuple[str, str]]:
    found = set()
    for entry in options.get("personal_id_columns_acknowledged") or []:
        if isinstance(entry, Mapping):
            found.add((str(entry.get("source_id")), str(entry.get("column_key"))))
    return found


async def counts(conn: Connection, ctx: OrgContext, batch_id: UUID) -> dict[str, Any]:
    """Staged rows by status and by entity type, and source rows per source."""
    cur = await conn.execute(
        "select status, entity_type, count(*) as n from import_rows"
        " where organization_id = %s and batch_id = %s group by status, entity_type",
        (ctx.org.id, batch_id),
    )
    by_status: dict[str, int] = {}
    by_entity: dict[str, int] = {}
    for row in await cur.fetchall():
        by_status[row["status"]] = by_status.get(row["status"], 0) + int(row["n"])
        by_entity[row["entity_type"]] = by_entity.get(row["entity_type"], 0) + int(row["n"])
    cur = await conn.execute(
        "select source_id, count(distinct source_row_number) as n from import_rows"
        " where organization_id = %s and batch_id = %s group by source_id",
        (ctx.org.id, batch_id),
    )
    per_source = {str(row["source_id"]): int(row["n"]) for row in await cur.fetchall()}
    return {
        "rows": sum(by_status.values()),
        "source_rows": sum(per_source.values()),
        "by_status": by_status,
        "by_entity": by_entity,
        "by_source": per_source,
    }


async def cancel_batch(conn: Connection, ctx: OrgContext, batch_id: UUID) -> dict[str, Any]:
    """ "Avbryt import": status `cancelled` and its staged rows deleted (the batch and its
    sources stay as the record that it happened)."""
    await editable_batch(conn, ctx, batch_id)
    cur = await conn.execute(
        "delete from import_rows where organization_id = %s and batch_id = %s",
        (ctx.org.id, batch_id),
    )
    removed = cur.rowcount
    await conn.execute(
        "update import_batches set status = 'cancelled', last_activity_at = now()"
        " where organization_id = %s and id = %s",
        (ctx.org.id, batch_id),
    )
    await log_audit(
        conn,
        ctx,
        "import.cancelled",
        ("import_batch", batch_id),
        {"batch_id": str(batch_id), "reason": "cancelled", "rows": removed},
    )
    return await batch_row(conn, ctx, batch_id)


# --- sources ---------------------------------------------------------------------------


async def list_sources(conn: Connection, ctx: OrgContext, batch_id: UUID) -> list[dict[str, Any]]:
    cur = await conn.execute(
        f"select {_SOURCE_COLUMNS} from import_sources"  # noqa: S608 - fixed column list
        " where organization_id = %s and batch_id = %s order by position, created_at",
        (ctx.org.id, batch_id),
    )
    return [dict(row) for row in await cur.fetchall()]


async def source_row(
    conn: Connection, ctx: OrgContext, batch_id: UUID, source_id: UUID
) -> dict[str, Any]:
    cur = await conn.execute(
        f"select {_SOURCE_COLUMNS} from import_sources"  # noqa: S608 - fixed column list
        " where organization_id = %s and batch_id = %s and id = %s",
        (ctx.org.id, batch_id, source_id),
    )
    row = await cur.fetchone()
    if row is None:
        raise ApiError(404, "not_found")
    return dict(row)


async def add_source(
    conn: Connection, ctx: OrgContext, batch_id: UUID, values: Mapping[str, Any]
) -> dict[str, Any]:
    batch = await editable_batch(conn, ctx, batch_id)
    existing = await list_sources(conn, ctx, batch_id)
    if len(existing) >= limits.MAX_SOURCES_PER_BATCH:
        raise ApiError(422, "import_too_many_sources")
    if values.get("row_count") and values["row_count"] > limits.MAX_ROWS_PER_SOURCE:
        raise ApiError(422, "import_source_too_many_rows")
    position = max((s["position"] for s in existing), default=-1) + 1
    columns = (
        "file_name",
        "sheet_name",
        "file_size_bytes",
        "file_sha256",
        "row_count",
        "header_row_index",
        "encoding",
        "delimiter",
        "shape",
    )
    try:
        async with conn.transaction():
            cur = await conn.execute(
                "insert into import_sources (organization_id, batch_id, position, file_name,"  # noqa: S608 - fixed column list
                " sheet_name, file_size_bytes, file_sha256, row_count, header_row_index,"
                " encoding, delimiter, shape) values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s,"
                f" %s, %s) returning {_SOURCE_COLUMNS}",
                (ctx.org.id, batch_id, position, *(values.get(c) for c in columns)),
            )
    except psycopg.errors.UniqueViolation:
        raise ApiError(409, "import_source_duplicate") from None
    row = await cur.fetchone()
    assert row is not None  # noqa: S101 - insert returning
    await log_audit(
        conn,
        ctx,
        "import.source_added",
        ("import_batch", batch_id),
        {"batch_id": str(batch_id), "source_id": str(row["id"]), "shape": row["shape"]},
    )
    await touch(conn, ctx, batch)
    return dict(row)


async def update_source(
    conn: Connection,
    ctx: OrgContext,
    batch_id: UUID,
    source_id: UUID,
    values: Mapping[str, Any],
) -> dict[str, Any]:
    batch = await editable_batch(conn, ctx, batch_id)
    await source_row(conn, ctx, batch_id, source_id)
    if values.get("row_count") and values["row_count"] > limits.MAX_ROWS_PER_SOURCE:
        raise ApiError(422, "import_source_too_many_rows")
    for column in ("header_row_index", "shape", "column_mapping", "row_count"):
        if column in values:
            value = values[column]
            await conn.execute(
                f"update import_sources set {column} = %s"  # noqa: S608 - fixed column names
                " where organization_id = %s and batch_id = %s and id = %s",
                (
                    Jsonb(value) if column == "column_mapping" else value,
                    ctx.org.id,
                    batch_id,
                    source_id,
                ),
            )
    await touch(conn, ctx, batch)
    return await source_row(conn, ctx, batch_id, source_id)


async def delete_source(conn: Connection, ctx: OrgContext, batch_id: UUID, source_id: UUID) -> None:
    batch = await editable_batch(conn, ctx, batch_id)
    if batch["status"] != "draft":
        raise ApiError(409, "import_not_editable", details={"status": batch["status"]})
    await source_row(conn, ctx, batch_id, source_id)
    await conn.execute(
        "delete from import_rows where organization_id = %s and batch_id = %s and source_id = %s",
        (ctx.org.id, batch_id, source_id),
    )
    await conn.execute(
        "delete from import_sources where organization_id = %s and batch_id = %s and id = %s",
        (ctx.org.id, batch_id, source_id),
    )
    await touch(conn, ctx, batch)


# --- staged rows -----------------------------------------------------------------------


async def stage_chunk(
    conn: Connection,
    ctx: OrgContext,
    batch_id: UUID,
    source_id: UUID,
    chunk: int,
    rows: Sequence[tuple[int, Mapping[str, Any]]],
) -> int:
    """Stage `(source_row_number, cells)` pairs; chunk 0 first clears the source's rows.
    Returns how many staged rows were written."""
    if len(rows) > limits.MAX_ROWS_PER_REQUEST:
        raise ApiError(413, "import_chunk_too_large")
    batch = await editable_batch(conn, ctx, batch_id)
    source = await source_row(conn, ctx, batch_id, source_id)
    mapping = staging.mapped_columns(source["column_mapping"], source["shape"])
    acknowledged = [
        column_key
        for source_key, column_key in _acknowledged(batch["options"])
        if source_key == str(source_id)
    ]
    flagged = staging.personal_id_column([cells for _, cells in rows], mapping, acknowledged)
    if flagged is not None:
        raise ApiError(422, "personal_id_column", details={"column_key": flagged})
    if chunk == 0:
        await conn.execute(
            "delete from import_rows where organization_id = %s and batch_id = %s"
            " and source_id = %s",
            (ctx.org.id, batch_id, source_id),
        )
    numbers = {number for number, _ in rows}
    if len(numbers) != len(rows):
        raise ApiError(422, "invalid_field", details={"field": "rows", "reason": "duplicate_row"})
    cur = await conn.execute(
        "select source_id, source_row_number from import_rows"
        " where organization_id = %s and batch_id = %s group by source_id, source_row_number",
        (ctx.org.id, batch_id),
    )
    staged = {(r["source_id"], r["source_row_number"]) for r in await cur.fetchall()}
    if any((source_id, number) in staged for number in numbers):
        raise ApiError(422, "invalid_field", details={"field": "rows", "reason": "already_staged"})
    in_source = sum(1 for s, _ in staged if s == source_id) + len(numbers)
    if in_source > limits.MAX_ROWS_PER_SOURCE:
        raise ApiError(422, "import_source_too_many_rows")
    if len(staged) + len(numbers) > limits.MAX_ROWS_PER_BATCH:
        raise ApiError(422, "import_batch_too_many_rows")

    params = []
    for number, cells in rows:
        group_key = f"{source_id}:{number}"
        for part in staging.stage_row(source["shape"], mapping, cells):
            params.append(
                (
                    ctx.org.id,
                    batch_id,
                    source_id,
                    number,
                    part.entity_type,
                    group_key,
                    Jsonb(part.values),
                    Jsonb(part.issues),
                    part.status,
                )
            )
    if params:
        async with conn.cursor() as cursor:
            await cursor.executemany(
                "insert into import_rows (organization_id, batch_id, source_id,"
                " source_row_number, entity_type, group_key, values, issues, status)"
                " values (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                params,
            )
    await touch(conn, ctx, batch)
    return len(params)


def encode_row_cursor(source_id: UUID, number: int, row_id: UUID) -> str:
    return base64.urlsafe_b64encode(f"{source_id}|{number}|{row_id}".encode()).decode()


def decode_row_cursor(cursor: str) -> tuple[UUID, int, UUID]:
    try:
        source, number, row_id = base64.urlsafe_b64decode(cursor.encode()).decode().split("|")
        return UUID(source), int(number), UUID(row_id)
    except (ValueError, binascii.Error):
        raise ApiError(422, "invalid_cursor") from None


_RECORD_TYPES = {"company": "company", "contact": "person", "deal": "deal"}


async def with_match_records(
    conn: Connection, ctx: OrgContext, rows: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Each row's `match_record` ({id, name, deleted}, or None): the existing record an
    `update` / `restore_and_update` row targets, for "Uppdaterar: Exempel Grossisten AB"
    (#59). Only records of the caller's organization are found."""
    wanted: dict[str, set[UUID]] = {}
    for row in rows:
        row["match_record"] = None
        if row.get("match_record_id") and row.get("match_reason") != "in_batch":
            record_type = _RECORD_TYPES[row["entity_type"]]
            wanted.setdefault(record_type, set()).add(row["match_record_id"])
    found = {}
    for record_type, ids in wanted.items():
        found.update(await matcher.find_records(conn, ctx.org.id, record_type, sorted(ids)))  # type: ignore[arg-type]
    for row in rows:
        record = found.get(row.get("match_record_id"))  # type: ignore[arg-type]
        if record is not None and row.get("match_reason") != "in_batch":
            row["match_record"] = {
                "id": str(record.id),
                "name": record.name,
                "deleted": record.deleted,
            }
    return await _with_result_records(conn, ctx, rows)


async def _with_result_records(
    conn: Connection, ctx: OrgContext, rows: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Each row's `result_record` ({id, name, deleted}, or None): the record the import
    wrote (#60), for the Importhistorik's "Post" column (#61), "I papperskorgen" once it
    was deleted (by the undo, say)."""
    wanted: dict[str, set[UUID]] = {}
    for row in rows:
        row["result_record"] = None
        if row.get("result_record_id"):
            record_type = _RECORD_TYPES[row["entity_type"]]
            wanted.setdefault(record_type, set()).add(row["result_record_id"])
    found = {}
    for record_type, ids in wanted.items():
        found.update(await matcher.find_records(conn, ctx.org.id, record_type, sorted(ids)))  # type: ignore[arg-type]
    for row in rows:
        record = found.get(row.get("result_record_id"))  # type: ignore[arg-type]
        if record is not None:
            row["result_record"] = {
                "id": str(record.id),
                "name": record.name,
                "deleted": record.deleted,
            }
    return rows


async def list_rows(
    conn: Connection,
    ctx: OrgContext,
    batch_id: UUID,
    *,
    status: str | None,
    source_id: UUID | None,
    entity_type: str | None,
    after: str | None,
    limit: int,
    action: str | None = None,
) -> tuple[list[dict[str, Any]], str | None]:
    """Keyset page by (source_id, source_row_number, id)."""
    await batch_row(conn, ctx, batch_id)
    where = "organization_id = %s and batch_id = %s"
    params: list[Any] = [ctx.org.id, batch_id]
    for column, value in (
        ("status", status),
        ("source_id", source_id),
        ("entity_type", entity_type),
    ):
        if value is not None:
            where += f" and {column} = %s"
            params.append(value)
    if action is not None:
        where += " and planned_action = any(%s)"
        params.append(["update", "restore_and_update"] if action == "update" else [action])
    if after:
        params += list(decode_row_cursor(after))
        where += " and (source_id, source_row_number, id) > (%s, %s, %s)"
    cur = await conn.execute(
        f"select {_ROW_COLUMNS} from import_rows where {where}"  # noqa: S608 - fixed fragments
        " order by source_id, source_row_number, id limit %s",
        [*params, limit + 1],
    )
    rows = [dict(row) for row in await cur.fetchall()]
    more = len(rows) > limit
    rows = await with_match_records(conn, ctx, rows[:limit])
    cursor = None
    if more and rows:
        last = rows[-1]
        cursor = encode_row_cursor(last["source_id"], last["source_row_number"], last["id"])
    return rows, cursor


async def _row(conn: Connection, ctx: OrgContext, batch_id: UUID, row_id: UUID) -> dict[str, Any]:
    cur = await conn.execute(
        f"select {_ROW_COLUMNS} from import_rows"  # noqa: S608 - fixed column list
        " where organization_id = %s and batch_id = %s and id = %s for update",
        (ctx.org.id, batch_id, row_id),
    )
    row = await cur.fetchone()
    if row is None:
        raise ApiError(404, "not_found")
    return dict(row)


async def row_for_update(
    conn: Connection, ctx: OrgContext, batch_id: UUID, row_id: UUID
) -> dict[str, Any]:
    """One staged row of the batch, locked; 404 when it is not in the caller's
    organization's batch."""
    return await _row(conn, ctx, batch_id, row_id)


async def update_row(
    conn: Connection,
    ctx: OrgContext,
    batch_id: UUID,
    row_id: UUID,
    *,
    values: Mapping[str, Any] | None,
    excluded: bool | None,
) -> dict[str, Any]:
    """Edit values (normalized and validated again) and/or exclude or include the row."""
    batch = await editable_batch(conn, ctx, batch_id)
    row = await _row(conn, ctx, batch_id, row_id)
    new_values, issues = row["values"], row["issues"]
    if values is not None:
        raw = staging.as_raw(row["entity_type"], row["values"])
        # Invalid cells live only in their issue: keep them unless this edit replaces them.
        for issue in row["issues"]:
            if issue.get("input") is not None and issue.get("field") not in values:
                raw.setdefault(str(issue["field"]), issue["input"])
        for field, value in values.items():
            if value is None or (isinstance(value, str) and not value.strip()):
                raw.pop(field, None)
            else:
                raw[field] = str(value)[: staging.MAX_CELL_LENGTH]
        new_values, issues = staging.validate(row["entity_type"], raw)
    status = staging.status_of(issues)
    if excluded or (excluded is None and row["status"] == "excluded"):
        status = "excluded"
    await conn.execute(
        "update import_rows set values = %s, issues = %s, status = %s"
        " where organization_id = %s and batch_id = %s and id = %s",
        (Jsonb(new_values), Jsonb(issues), status, ctx.org.id, batch_id, row_id),
    )
    await touch(conn, ctx, batch)
    (updated,) = await with_match_records(conn, ctx, [await _row(conn, ctx, batch_id, row_id)])
    return updated


async def bulk(conn: Connection, ctx: OrgContext, batch_id: UUID, action: str) -> int:
    """`exclude_errors` ("Uteslut alla rader med fel") or `clear_invalid_optional`
    ("Rensa ogiltiga värden"); returns how many rows changed."""
    batch = await editable_batch(conn, ctx, batch_id)
    changed = 0
    if action == "exclude_errors":
        cur = await conn.execute(
            "update import_rows set status = 'excluded'"
            " where organization_id = %s and batch_id = %s and status = 'error'",
            (ctx.org.id, batch_id),
        )
        changed = cur.rowcount
    else:
        cur = await conn.execute(
            "select id, entity_type, values, issues, status from import_rows"
            " where organization_id = %s and batch_id = %s and status = 'error' for update",
            (ctx.org.id, batch_id),
        )
        for row in await cur.fetchall():
            cleared = staging.without_field_errors(row["entity_type"], row["values"], row["issues"])
            if cleared is None:
                continue
            new_values, issues = cleared
            await conn.execute(
                "update import_rows set values = %s, issues = %s, status = %s"
                " where organization_id = %s and id = %s",
                (
                    Jsonb(new_values),
                    Jsonb(issues),
                    staging.status_of(issues),
                    ctx.org.id,
                    row["id"],
                ),
            )
            changed += 1
    await touch(conn, ctx, batch)
    return changed
