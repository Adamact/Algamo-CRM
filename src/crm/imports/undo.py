"""Undo of a committed import (#61): "Ångra import".

    preview = await undo_preview(conn, ctx, batch_id)           # the dialog "Ångra import?"
    await start(conn, ctx, batch_id, include_conflicts=False)   # committed → undoing
    while (await run_chunk(db, org_id, batch_id)).more: ...      # the job, chunk by chunk

The undo works through the KUN services, like the commit, in chunks of 250 rows (deals,
then contacts, then companies) under the batch's advisory lock. Each chunk advances a
cursor in `progress.undo` in the same transaction, so a retried or second worker never
undoes a row twice. History says `source = 'import_undo'`, `source_ref` = the batch id,
actor = the user who chose "Ångra import". Nothing in history is deleted or rewritten.

Per committed row:

- `create`: the record is soft-deleted (Papperskorg, restorable one by one), unless it is
  a **conflict**: after the import it got a history event that is not the import's, or a
  new note, task, deal, contact or address. Conflicts are kept unless the user ticked "Ta
  bort även poster som ändrats efter importen".
- `update`: each field in `applied_values` goes back to `previous_values`, but only while
  the record still holds the imported value; a field edited since is left alone and
  listed ("Telefon på Exempel Grossisten AB ändrades efter importen och lämnades orört").
  Addresses the import added are removed while present and not primary.
- `restore_and_update`: as `update`, then the record goes back to the Papperskorg.
- Notes "Importerade uppgifter" the import created are soft-deleted.
- A record merged into another since (#62) is left alone.

Undo is possible until `undo_expires_at` (30 days), by the importer or an org admin.
"""

import logging
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from psycopg.types.json import Jsonb

from crm.audit.service import log_audit, log_audit_as
from crm.core import clock
from crm.core.db import Database
from crm.core.errors import ApiError
from crm.history.context import set_history_context
from crm.imports import repo
from crm.imports.commit import importer_context
from crm.imports.records import RECORD_TYPE, TABLES, RecordType
from crm.imports.update_policy import same_field_value
from crm.kunder import companies, deals, notes, people
from crm.kunder.custom_fields import PREFIX as CUSTOM_PREFIX
from crm.privacy.provenance import PROVENANCE, restore_provenance
from crm.tenant.context import OrgContext
from crm.tenant.tx import Connection, system_tx

logger = logging.getLogger(__name__)

CHUNK_SIZE = 250
UNDOABLE = ("committed", "partially_committed")
# Shown in the preview and kept in the result; the counts are exact.
LIST_LIMIT = 200
# Deals first: they point at contacts and companies.
_RANK = "case r.entity_type when 'deal' then 0 when 'contact' then 1 else 2 end"

ConflictReason = Literal["changed", "related", "merged"]


def job_id(batch_id: UUID) -> str:
    return f"import-undo:{batch_id}"


@dataclass(frozen=True)
class ChunkResult:
    more: bool
    done: int = 0


# --- who and when ------------------------------------------------------------------------


def check_undoable(batch: Mapping[str, Any], now: datetime | None = None) -> None:
    if batch["status"] not in UNDOABLE:
        raise ApiError(409, "import_not_undoable", details={"status": batch["status"]})
    expires = batch.get("undo_expires_at")
    if expires is None or expires <= (now or clock.now()):
        raise ApiError(409, "import_undo_expired")


# --- what the undo would do --------------------------------------------------------------


_NAME_SQL: dict[RecordType, str] = {
    "company": "t.name",
    "person": "nullif(btrim(concat_ws(' ', t.first_name, t.last_name)), '')",
    "deal": "t.name",
}

# Related rows that make a created record "changed after the import".
_RELATED: dict[RecordType, tuple[str, ...]] = {
    "company": (
        "select 1 from note_links l where l.organization_id = t.organization_id"
        " and l.company_id = t.id and l.created_at > %(at)s and l.deleted_at is null",
        "select 1 from task_links l where l.organization_id = t.organization_id"
        " and l.company_id = t.id and l.created_at > %(at)s and l.deleted_at is null",
        "select 1 from deals d where d.organization_id = t.organization_id"
        " and d.company_id = t.id and d.created_at > %(at)s and d.deleted_at is null",
        "select 1 from people p where p.organization_id = t.organization_id"
        " and p.company_id = t.id and p.created_at > %(at)s and p.deleted_at is null",
    ),
    "person": (
        "select 1 from note_links l where l.organization_id = t.organization_id"
        " and l.person_id = t.id and l.created_at > %(at)s and l.deleted_at is null",
        "select 1 from task_links l where l.organization_id = t.organization_id"
        " and l.person_id = t.id and l.created_at > %(at)s and l.deleted_at is null",
        "select 1 from deals d where d.organization_id = t.organization_id"
        " and d.primary_contact_id = t.id and d.created_at > %(at)s and d.deleted_at is null",
        "select 1 from person_emails e where e.organization_id = t.organization_id"
        " and e.person_id = t.id and e.created_at > %(at)s and e.deleted_at is null",
    ),
    "deal": (
        "select 1 from note_links l where l.organization_id = t.organization_id"
        " and l.deal_id = t.id and l.created_at > %(at)s and l.deleted_at is null",
        "select 1 from task_links l where l.organization_id = t.organization_id"
        " and l.deal_id = t.id and l.created_at > %(at)s and l.deleted_at is null",
    ),
}


def _conflict_sql(record_type: RecordType) -> str:
    """Created records of the batch, live, with why they would be kept (or null)."""
    related = " or ".join(f"exists ({q})" for q in _RELATED[record_type])
    return (
        f"select r.id as row_id, t.id, {_NAME_SQL[record_type]} as name,"  # noqa: S608 - fixed
        " case"
        "  when t.merged_into_id is not null then 'merged'"
        "  when exists (select 1 from record_events e where e.organization_id = t.organization_id"
        "   and e.entity_type = %(entity)s and e.entity_id = t.id and e.occurred_at > %(at)s"
        "   and e.source_ref is distinct from %(batch)s) then 'changed'"
        f"  when {related} then 'related'"
        " end as reason"
        f" from import_rows r join {TABLES[record_type]} t"
        " on t.organization_id = r.organization_id and t.id = r.result_record_id"
        " where r.organization_id = %(org)s and r.batch_id = %(batch_id)s"
        " and r.status = 'committed' and r.planned_action = 'create'"
        " and r.entity_type = %(row_entity)s and t.deleted_at is null"
    )


def _merged_column(record_type: RecordType, sql: str) -> str:
    # Deals cannot be merged (#62): no `merged_into_id`.
    return sql.replace("t.merged_into_id is not null", "false") if record_type == "deal" else sql


async def created_records(
    conn: Connection,
    org_id: UUID,
    batch: Mapping[str, Any],
    entity: str,
    row_ids: Sequence[UUID] | None = None,
) -> list[dict[str, Any]]:
    """The live records the batch created for `entity`, each with its conflict (or None)."""
    record_type = RECORD_TYPE[entity]
    sql = _merged_column(record_type, _conflict_sql(record_type))
    params: dict[str, Any] = {
        "org": org_id,
        "batch_id": batch["id"],
        "batch": str(batch["id"]),
        "entity": record_type,
        "row_entity": entity,
        "at": batch["committed_at"],
    }
    if row_ids is not None:
        sql += " and r.id = any(%(rows)s)"
        params["rows"] = list(row_ids)
    cur = await conn.execute(sql, params)
    return [dict(row) for row in await cur.fetchall()]


def _stored(row: Mapping[str, Any], field: str) -> Any:
    if field.startswith(CUSTOM_PREFIX):
        return (row.get("custom_fields") or {}).get(field[len(CUSTOM_PREFIX) :])
    return row.get(field)


def _jsonish(value: Any) -> Any:
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return value


def still_applied(field: str, current: Any, applied: Any) -> bool:
    """Whether the record still holds the value the import wrote (normalized)."""
    return same_field_value(field, _jsonish(current), _jsonish(applied))


async def _records(
    conn: Connection, org_id: UUID, record_type: RecordType, ids: Iterable[UUID]
) -> dict[UUID, dict[str, Any]]:
    wanted = list({i for i in ids if i is not None})
    if not wanted:
        return {}
    cur = await conn.execute(
        f"select t.*, {_NAME_SQL[record_type]} as display_name"  # noqa: S608 - fixed
        f" from {TABLES[record_type]} t where t.organization_id = %s and t.id = any(%s)",
        (org_id, wanted),
    )
    return {row["id"]: dict(row) for row in await cur.fetchall()}


async def _updated_rows(
    conn: Connection, org_id: UUID, batch_id: UUID, row_ids: Sequence[UUID] | None = None
) -> list[dict[str, Any]]:
    sql = (
        "select id, entity_type, planned_action, result_record_id, previous_values,"
        " applied_values from import_rows where organization_id = %s and batch_id = %s"
        " and status = 'committed' and planned_action in ('update', 'restore_and_update')"
    )
    params: list[Any] = [org_id, batch_id]
    if row_ids is not None:
        sql += " and id = any(%s)"
        params.append(list(row_ids))
    cur = await conn.execute(sql, params)
    return [dict(row) for row in await cur.fetchall()]


_NOT_FIELDS = ("emails", "import_note", "restored", PROVENANCE)


def _fields(applied: Mapping[str, Any] | None) -> list[str]:
    return [f for f in (applied or {}) if f not in _NOT_FIELDS]


async def undo_preview(conn: Connection, ctx: OrgContext, batch_id: UUID) -> dict[str, Any]:
    """`GET /imports/{id}/undo-preview`: what "Ångra import" would do, read-only."""
    batch = await repo.batch_row(conn, ctx, batch_id)
    check_undoable(batch)
    org = ctx.org.id
    created: dict[str, int] = {}
    conflicts: list[dict[str, Any]] = []
    for entity in ("company", "contact", "deal"):
        for record in await created_records(conn, org, batch, entity):
            if record["reason"]:
                conflicts.append(
                    {
                        "entity_type": entity,
                        "record_id": str(record["id"]),
                        "name": record["name"],
                        "reason": record["reason"],
                    }
                )
            else:
                created[entity] = created.get(entity, 0) + 1
    updated: dict[str, int] = {}
    restored: dict[str, int] = {}
    kept: list[dict[str, Any]] = []
    rows = await _updated_rows(conn, org, batch_id)
    by_type: dict[RecordType, list[dict[str, Any]]] = {}
    for row in rows:
        by_type.setdefault(RECORD_TYPE[row["entity_type"]], []).append(row)
    for record_type, typed in by_type.items():
        records = await _records(conn, org, record_type, (r["result_record_id"] for r in typed))
        for row in typed:
            record = records.get(row["result_record_id"])
            if record is None or record.get("merged_into_id") is not None:
                continue
            entity = row["entity_type"]
            reverts = 0
            for field in _fields(row["applied_values"]):
                if still_applied(field, _stored(record, field), row["applied_values"][field]):
                    reverts += 1
                else:
                    kept.append(
                        {
                            "entity_type": entity,
                            "record_id": str(record["id"]),
                            "name": record["display_name"],
                            "field": field,
                        }
                    )
            if row["planned_action"] == "restore_and_update":
                if record.get("deleted_at") is None:
                    restored[entity] = restored.get(entity, 0) + 1
            elif reverts:
                updated[entity] = updated.get(entity, 0) + 1
    return {
        "created": created,
        "updated": updated,
        "restored": restored,
        "conflicts": conflicts[:LIST_LIMIT],
        "conflict_count": len(conflicts),
        "fields_kept": kept[:LIST_LIMIT],
        "fields_kept_count": len(kept),
        "undo_expires_at": batch["undo_expires_at"],
    }


# --- starting ----------------------------------------------------------------------------


async def start(
    conn: Connection, ctx: OrgContext, batch_id: UUID, *, include_conflicts: bool
) -> dict[str, Any]:
    """`committed` → `undoing` (or an `undoing` batch again: resume)."""
    batch = await repo.batch_row(conn, ctx, batch_id, lock=True)
    repo.assert_may_manage(ctx, batch)
    if batch["status"] == "undoing":
        return batch
    check_undoable(batch)
    cur = await conn.execute(
        "select count(*) as n from import_rows where organization_id = %s and batch_id = %s"
        " and status = 'committed'",
        (ctx.org.id, batch_id),
    )
    total = int((await cur.fetchone() or {"n": 0})["n"])
    progress = dict(batch.get("progress") or {})
    progress["undo"] = {
        "done": 0,
        "total": total,
        "include_conflicts": include_conflicts,
        "user_id": str(ctx.user.id),
        "after": None,
    }
    await conn.execute(
        "update import_batches set status = 'undoing', progress = %s, undone_by_user_id = %s,"
        " last_activity_at = now() where organization_id = %s and id = %s",
        (Jsonb(progress), ctx.user.id, ctx.org.id, batch_id),
    )
    return await repo.batch_row(conn, ctx, batch_id)


# --- the job's chunks --------------------------------------------------------------------


_NEXT_ROWS = f"""
select r.id, r.entity_type, r.planned_action, r.result_record_id, r.previous_values,
       r.applied_values, {_RANK} as rank
from import_rows r
where r.organization_id = %(org)s and r.batch_id = %(batch)s and r.status = 'committed'
  and r.result_record_id is not null
  and (%(rank)s::int is null or ({_RANK}, r.id) > (%(rank)s::int, %(after)s::uuid))
order by {_RANK}, r.id
limit %(limit)s
"""  # noqa: S608 - fixed fragments


@dataclass
class _Outcome:
    """What the undo did so far, kept in `counts.undo` between chunks (lists capped)."""

    deleted: dict[str, int]
    reverted: dict[str, int]
    kept: list[dict[str, Any]]
    kept_count: int
    fields_kept: list[dict[str, Any]]
    fields_kept_count: int

    @classmethod
    def of(cls, stored: Mapping[str, Any] | None) -> "_Outcome":
        stored = stored or {}
        return cls(
            dict(stored.get("deleted") or {}),
            dict(stored.get("reverted") or {}),
            list(stored.get("kept") or []),
            int(stored.get("kept_count") or 0),
            list(stored.get("fields_kept") or []),
            int(stored.get("fields_kept_count") or 0),
        )

    def keep(self, item: dict[str, Any]) -> None:
        self.kept_count += 1
        if len(self.kept) < LIST_LIMIT:
            self.kept.append(item)

    def keep_field(self, item: dict[str, Any]) -> None:
        self.fields_kept_count += 1
        if len(self.fields_kept) < LIST_LIMIT:
            self.fields_kept.append(item)

    def as_json(self) -> dict[str, Any]:
        return {
            "deleted": self.deleted,
            "reverted": self.reverted,
            "kept": self.kept,
            "kept_count": self.kept_count,
            "fields_kept": self.fields_kept,
            "fields_kept_count": self.fields_kept_count,
        }


async def run_chunk(db: Database, org_id: UUID, batch_id: UUID) -> ChunkResult:
    """Undo the next chunk; `more` is false once the batch is undone (or not undoing)."""
    async with system_tx(db, org_id, source="import_undo") as conn:
        await conn.execute("select pg_advisory_xact_lock(hashtext(%s))", (f"import:{batch_id}",))
        cur = await conn.execute(
            "select id, status, progress, counts, committed_at, undone_by_user_id"
            " from import_batches where organization_id = %s and id = %s for update",
            (org_id, batch_id),
        )
        batch = await cur.fetchone()
        if batch is None or batch["status"] != "undoing":
            return ChunkResult(more=False)
        state = dict((batch["progress"] or {}).get("undo") or {})
        ctx = await importer_context(conn, db, org_id, batch["undone_by_user_id"])
        cur = await conn.execute(
            "select string_agg(distinct file_name, ', ') as files from import_sources"
            " where organization_id = %s and batch_id = %s",
            (org_id, batch_id),
        )
        files = (await cur.fetchone() or {}).get("files")
        await set_history_context(
            conn,
            source="import_undo",
            source_ref=str(batch_id),
            # "Adam ångrade importen från kunder_2024.xlsx" in the timeline.
            detail={"file_name": files} if files else None,
            actor_type="user",
            user_id=ctx.user.id,
        )
        after = state.get("after") or {}
        cur = await conn.execute(
            _NEXT_ROWS,
            {
                "org": org_id,
                "batch": batch_id,
                "rank": after.get("rank"),
                "after": after.get("id"),
                "limit": CHUNK_SIZE,
            },
        )
        rows = [dict(r) for r in await cur.fetchall()]
        outcome = _Outcome.of((batch["counts"] or {}).get("undo"))
        if not rows:
            await _finish(conn, ctx, batch, outcome)
            return ChunkResult(more=False)
        undoer = _Undoer(conn, ctx, batch, bool(state.get("include_conflicts")), outcome)
        await undoer.prepare(rows)
        for row in rows:
            await undoer.undo(row)
        last = rows[-1]
        state["after"] = {"rank": last["rank"], "id": str(last["id"])}
        state["done"] = int(state.get("done", 0)) + len(rows)
        await conn.execute(
            "update import_batches set progress = progress || %s,"
            " counts = counts || %s, last_activity_at = now()"
            " where organization_id = %s and id = %s",
            (Jsonb({"undo": state}), Jsonb({"undo": outcome.as_json()}), org_id, batch_id),
        )
    logger.info("import undo chunk", extra={"batch_id": str(batch_id), "rows": len(rows)})
    return ChunkResult(more=True, done=len(rows))


async def _finish(
    conn: Connection, ctx: OrgContext, batch: Mapping[str, Any], outcome: _Outcome
) -> None:
    batch_id = batch["id"]
    await conn.execute(
        "update import_batches set status = 'undone', undone_at = now(),"
        " last_activity_at = now() where organization_id = %s and id = %s",
        (ctx.org.id, batch_id),
    )
    summary = outcome.as_json()
    await log_audit(
        conn,
        ctx,
        "import.undone",
        ("import_batch", batch_id),
        {
            "batch_id": str(batch_id),
            "deleted": summary["deleted"],
            "reverted": summary["reverted"],
            "kept": summary["kept_count"],
            "fields_kept": summary["fields_kept_count"],
        },
    )


async def fail(db: Database, org_id: UUID, batch_id: UUID, code: str) -> None:
    """The undo cannot go on: back to the batch's committed state, with the reason."""
    async with system_tx(db, org_id, source="import_undo") as conn:
        cur = await conn.execute(
            "update import_batches set status = case when counts -> 'result' ->> 'failed'"
            " is not null and (counts -> 'result' ->> 'failed')::int > 0"
            " then 'partially_committed' else 'committed' end,"
            " progress = progress || %s where organization_id = %s and id = %s"
            " and status = 'undoing'",
            (Jsonb({"undo_error": code}), org_id, batch_id),
        )
        if cur.rowcount:
            await log_audit_as(
                conn,
                organization_id=org_id,
                actor_user_id=None,
                actor_type="system",
                request_id=None,
                action="import.failed",
                target=("import_batch", batch_id),
                metadata={"batch_id": str(batch_id), "code": f"undo:{code}"},
            )


class _Undoer:
    """Undoes the rows of one chunk, each in a savepoint."""

    def __init__(
        self,
        conn: Connection,
        ctx: OrgContext,
        batch: Mapping[str, Any],
        include_conflicts: bool,
        outcome: _Outcome,
    ) -> None:
        self.conn = conn
        self.ctx = ctx
        self.batch = batch
        self.include_conflicts = include_conflicts
        self.outcome = outcome
        self.created: dict[UUID, dict[str, Any]] = {}

    async def prepare(self, rows: Sequence[Mapping[str, Any]]) -> None:
        """The chunk's created records with their conflicts, in one query per entity."""
        for entity in ("deal", "contact", "company"):
            ids = [
                r["id"]
                for r in rows
                if r["entity_type"] == entity and r["planned_action"] == "create"
            ]
            if ids:
                for record in await created_records(
                    self.conn, self.ctx.org.id, self.batch, entity, ids
                ):
                    self.created[record["row_id"]] = record

    async def undo(self, row: Mapping[str, Any]) -> None:
        entity = row["entity_type"]
        try:
            async with self.conn.transaction():
                await self._import_notes(row)
                if row["planned_action"] == "create":
                    await self._undo_create(row)
                else:
                    await self._undo_update(row)
        except ApiError as error:
            # The record changed in a way the service refuses (e.g. its company is in the
            # Papperskorg): kept, and listed.
            self.outcome.keep(
                {
                    "entity_type": entity,
                    "record_id": str(row["result_record_id"]),
                    "reason": error.code,
                }
            )

    def _count(self, bucket: dict[str, int], entity: str) -> None:
        bucket[entity] = bucket.get(entity, 0) + 1

    async def _undo_create(self, row: Mapping[str, Any]) -> None:
        entity = row["entity_type"]
        record = self.created.get(row["id"])
        if record is None:
            return  # already in the Papperskorg
        reason = record["reason"]
        if reason == "merged" or (reason and not self.include_conflicts):
            self.outcome.keep(
                {
                    "entity_type": entity,
                    "record_id": str(record["id"]),
                    "name": record["name"],
                    "reason": reason,
                }
            )
            return
        await _delete(self.conn, self.ctx, RECORD_TYPE[entity], record["id"])
        self._count(self.outcome.deleted, entity)

    async def _undo_update(self, row: Mapping[str, Any]) -> None:
        entity = row["entity_type"]
        record_type = RECORD_TYPE[entity]
        record_id = row["result_record_id"]
        records = await _records(self.conn, self.ctx.org.id, record_type, [record_id])
        record = records.get(record_id)
        if record is None or record.get("merged_into_id") is not None:
            return
        applied = row["applied_values"] or {}
        previous = row["previous_values"] or {}
        edits: list[tuple[str, Any, Any]] = []
        for field in _fields(applied):
            current = _stored(record, field)
            if still_applied(field, current, applied[field]):
                edits.append((field, current, previous.get(field)))
            else:
                self.outcome.keep_field(
                    {
                        "entity_type": entity,
                        "record_id": str(record_id),
                        "name": record["display_name"],
                        "field": field,
                    }
                )
        if record.get("deleted_at") is not None:
            # In the Papperskorg again already: nothing to revert there.
            return
        if edits:
            await _edit(self.conn, self.ctx, record_type, record_id, edits)
        if record_type == "person" and applied.get("emails"):
            await self._remove_added_emails(record_id, applied["emails"])
        if record_type == "person" and PROVENANCE in previous:
            current = {
                "data_source": record.get("data_source"),
                "data_source_detail": record.get("data_source_detail"),
            }
            if current == applied.get(PROVENANCE):
                await restore_provenance(
                    self.conn, self.ctx.org.id, record_id, previous[PROVENANCE]
                )
        if row["planned_action"] == "restore_and_update":
            await _delete(self.conn, self.ctx, record_type, record_id)
            self._count(self.outcome.deleted, entity)
        elif edits:
            self._count(self.outcome.reverted, entity)

    async def _remove_added_emails(self, person_id: UUID, added: Iterable[str]) -> None:
        cur = await self.conn.execute(
            "select id from person_emails where organization_id = %s and person_id = %s"
            " and email = any(%s) and not is_primary and deleted_at is null",
            (self.ctx.org.id, person_id, [str(a).lower() for a in added]),
        )
        for email in await cur.fetchall():
            await people.remove_email(self.conn, self.ctx, person_id, email["id"])

    async def _import_notes(self, row: Mapping[str, Any]) -> None:
        """ "Importerade uppgifter" on the row's record, created by this batch."""
        if not (row["applied_values"] or {}).get("import_note"):
            return
        column = {"company": "company_id", "person": "person_id", "deal": "deal_id"}[
            RECORD_TYPE[row["entity_type"]]
        ]
        cur = await self.conn.execute(
            f"select n.id from notes n join note_links l on l.organization_id = n.organization_id"  # noqa: S608
            f" and l.note_id = n.id and l.{column} = %(record)s"
            " where n.organization_id = %(org)s and n.deleted_at is null"
            " and exists (select 1 from record_events e where e.organization_id = n.organization_id"
            " and e.entity_type = 'note' and e.entity_id = n.id and e.action = 'created'"
            " and e.source_ref = %(batch)s)",
            {
                "org": self.ctx.org.id,
                "record": row["result_record_id"],
                "batch": str(self.batch["id"]),
            },
        )
        for note in await cur.fetchall():
            await notes.delete_note(self.conn, self.ctx, note["id"])


async def _delete(conn: Connection, ctx: OrgContext, record_type: str, record_id: UUID) -> None:
    if record_type == "company":
        await companies.delete_company(conn, ctx, record_id)
    elif record_type == "person":
        await people.delete_person(conn, ctx, record_id)
    else:
        await deals.delete_deal(conn, ctx, record_id)


async def _edit(
    conn: Connection,
    ctx: OrgContext,
    record_type: str,
    record_id: UUID,
    edits: Sequence[tuple[str, Any, Any]],
) -> None:
    if record_type == "company":
        await companies.update_company_fields(
            conn, ctx, record_id, edits, confirm_personal_number=True
        )
    elif record_type == "person":
        await people.update_person_fields(conn, ctx, record_id, edits)
    else:
        await deals.update_deal_fields(conn, ctx, record_id, edits)
