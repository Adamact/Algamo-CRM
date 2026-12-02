"""Merge two companies or two contacts (#62).

    result = await merge_records(conn, ctx, "company", survivor_id, merged_id,
                                 field_choices={"phone": "merged"},
                                 expected_updated_at={survivor_id: ..., merged_id: ...})

One transaction (the caller's `org_tx(ctx, source="merge")`):
- both rows locked in id order; same organization, both live (not deleted, not merged);
  a stale `updated_at` is 409 `stale_write` ("Posten har ändrats - kontrollera igen");
- companies with different org.nr need `confirm_different_org_numbers`;
- the merged record is soft-deleted with `merged_into_id` first, so the survivor can take
  its unique keys (org.nr is unique among live rows);
- the survivor takes the chosen fields (only changed ones become history rows, source
  `merge`) and the merged record's custom-field values it lacks;
- every registered relation (crm.merge.registry) is re-pointed and recorded; junction
  duplicates are soft-deleted and recorded; the merged contact's addresses become extra
  addresses of the survivor (its primary stays);
- `merge_operations` keeps both snapshots, the choices and the moved rows for undo.

Listeners (`register_merge_listener`) are called by the API after the commit.
"""

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from uuid import UUID

from psycopg import sql
from psycopg.types.json import Jsonb

from crm.audit.service import log_audit
from crm.auth.permissions import can, forbidden
from crm.core.errors import ApiError
from crm.entities.registry import REGISTRY
from crm.merge.registry import Relation, relations_for
from crm.tenant.context import OrgContext
from crm.tenant.tx import Connection

TABLES = {"company": "companies", "person": "people"}
# Never taken from the other record.
SYSTEM_FIELDS = frozenset(
    {
        "id", "organization_id", "created_at", "created_by_user_id", "updated_at",
        "updated_by_user_id", "deleted_at", "deleted_by_user_id", "merged_into_id",
        "custom_fields", "search_vector",
    }
)  # fmt: skip
CHAIN_DEPTH = 10
# A contact's opt-out travels as one: taken whole when the merged contact had opted out.
PRIVACY_FIELDS = ("do_not_contact", "objected_at", "objection_note")


def _empty(value: Any) -> bool:
    return value is None or value == "" or value is False


@dataclass(frozen=True)
class MergeEvent:
    organization_id: UUID
    entity_type: str
    survivor_id: UUID
    merged_id: UUID
    moved_emails: tuple[str, ...] = ()
    undone: bool = False


Listener = Callable[[MergeEvent], Awaitable[None]]
_listeners: list[Listener] = []


def register_merge_listener(listener: Listener) -> Callable[[], None]:
    """Called after a merge or an undo commits (not when it rolls back)."""
    _listeners.append(listener)
    return lambda: _listeners.remove(listener) if listener in _listeners else None


async def notify(event: MergeEvent) -> None:
    for listener in list(_listeners):
        await listener(event)


def table_for(entity_type: str) -> str:
    try:
        return TABLES[entity_type]
    except KeyError:
        raise ApiError(404, "not_found") from None


def mergeable_fields(entity_type: str) -> list[str]:
    """The registry's editable columns: what a field choice may take."""
    entity = REGISTRY.get(entity_type)
    return [
        name
        for name, spec in entity.fields.items()
        if spec.editable and not spec.computed and not spec.custom_key
        and name not in SYSTEM_FIELDS and name not in ("tags", "primary_email")
    ]  # fmt: skip


def require_rights(ctx: OrgContext) -> None:
    """Merging edits one record and deletes the other."""
    if not (can(ctx, "records.write") and can(ctx, "records.delete")):
        raise forbidden()


async def lock_rows(
    conn: Connection, ctx: OrgContext, entity_type: str, ids: list[UUID]
) -> dict[UUID, dict[str, Any]]:
    """The rows (as JSON-able dicts plus the raw row), locked in id order."""
    cur = await conn.execute(
        sql.SQL(
            "select t.*, to_jsonb(t) - 'search_vector' as _snapshot from {} t"
            " where t.organization_id = %s and t.id = any(%s) order by t.id for update"
        ).format(sql.Identifier(table_for(entity_type))),
        (ctx.org.id, sorted(ids)),
    )
    return {row["id"]: dict(row) for row in await cur.fetchall()}


def _live(row: Mapping[str, Any] | None) -> bool:
    return row is not None and row["deleted_at"] is None and row["merged_into_id"] is None


async def _count(conn: Connection, ctx: OrgContext, relation: Relation, record_id: UUID) -> int:
    where = sql.SQL("organization_id = %s and {} = %s").format(sql.Identifier(relation.column))
    params: list[Any] = [ctx.org.id, record_id]
    if relation.type_column:
        where += sql.SQL(" and {} = %s").format(sql.Identifier(relation.type_column))
        params.append(relation.type_value)
    # Trusted SQL from the registry, never input.
    where += sql.SQL(" and ") + sql.SQL(relation.live_condition)  # type: ignore[arg-type]
    if relation.table == "people" and relation.column == "company_id":
        where += sql.SQL(" and merged_into_id is null")
    cur = await conn.execute(
        sql.SQL("select count(*) as n from {} where ").format(sql.Identifier(relation.table))
        + where,
        params,
    )
    row = await cur.fetchone()
    return int(row["n"]) if row else 0


async def impact(
    conn: Connection, ctx: OrgContext, entity_type: str, record_id: UUID
) -> dict[str, int]:
    """Live related rows per `table.column` (the preview's "3 kontaktpersoner, …")."""
    return {
        f"{r.table}.{r.column}": await _count(conn, ctx, r, record_id)
        for r in relations_for(entity_type)
    }


async def preview(
    conn: Connection, ctx: OrgContext, entity_type: str, a: UUID, b: UUID
) -> dict[str, Any]:
    if a == b:
        raise ApiError(422, "same_record")
    rows = await lock_rows(conn, ctx, entity_type, [a, b])
    if not (_live(rows.get(a)) and _live(rows.get(b))):
        raise ApiError(404, "not_found")
    counts = {i: await impact(conn, ctx, entity_type, i) for i in (a, b)}
    totals = {i: sum(counts[i].values()) for i in (a, b)}
    # More relations wins; on a tie, the older record.
    survivor = max((a, b), key=lambda i: (totals[i], -rows[i]["created_at"].timestamp()))
    fields = mergeable_fields(entity_type)
    differing = [f for f in fields if rows[a].get(f) != rows[b].get(f)]
    return {
        "entity_type": entity_type,
        "default_survivor_id": str(survivor),
        "differing_fields": differing,
        "impact": {str(i): counts[i] for i in (a, b)},
        "updated_at": {str(i): rows[i]["updated_at"].isoformat() for i in (a, b)},
    }


async def _move_relation(
    conn: Connection, ctx: OrgContext, relation: Relation, survivor: UUID, merged: UUID
) -> list[dict[str, Any]]:
    if relation.on_merge is not None:
        return await relation.on_merge(conn, ctx, relation, survivor, merged)
    table, column = sql.Identifier(relation.table), sql.Identifier(relation.column)
    typed = (
        sql.SQL(" and {} = %s").format(sql.Identifier(relation.type_column))
        if relation.type_column
        else sql.SQL("")
    )
    type_params = [relation.type_value] if relation.type_column else []
    moved: list[dict[str, Any]] = []
    if relation.unique_with:
        # The merged record's live rows that the survivor already has: soft-delete them.
        same = sql.SQL(" and ").join(
            sql.SQL("s.{0} = m.{0}").format(sql.Identifier(c)) for c in relation.unique_with
        )
        cur = await conn.execute(
            sql.SQL(
                "update {table} m set deleted_at = now(), deleted_by_user_id = %s"
                " where m.organization_id = %s and m.{column} = %s and m.deleted_at is null{mtyped}"
                " and exists (select 1 from {table} s where s.organization_id = m.organization_id"
                " and s.{column} = %s and s.deleted_at is null and {same})"
                " returning m.id"
            ).format(
                table=table,
                column=column,
                same=same,
                mtyped=sql.SQL(" and m.{} = %s").format(sql.Identifier(relation.type_column))
                if relation.type_column
                else sql.SQL(""),
            ),
            [ctx.user.id, ctx.org.id, merged, *type_params, survivor],
        )
        moved += [
            {"table": relation.table, "row_id": str(r["id"]), "dropped": True}
            for r in await cur.fetchall()
        ]
    cur = await conn.execute(
        sql.SQL(
            "update {table} set {column} = %s where organization_id = %s and {column} = %s{typed}"
            " returning id"
        ).format(table=table, column=column, typed=typed),
        [survivor, ctx.org.id, merged, *type_params],
    )
    moved += [
        {"table": relation.table, "row_id": str(r["id"]), "column": relation.column,
         "from_id": str(merged)}
        for r in await cur.fetchall()
    ]  # fmt: skip
    return moved


async def _move_emails(
    conn: Connection, ctx: OrgContext, survivor: UUID, merged: UUID
) -> tuple[list[dict[str, Any]], list[str]]:
    """The merged contact's addresses become extra addresses of the survivor."""
    cur = await conn.execute(
        "select id, email, is_primary from person_emails where organization_id = %s"
        " and person_id = %s",
        (ctx.org.id, merged),
    )
    rows = list(await cur.fetchall())
    if rows:
        await conn.execute(
            "update person_emails set person_id = %s, is_primary = false"
            " where organization_id = %s and person_id = %s",
            (survivor, ctx.org.id, merged),
        )
    moved = [
        {"table": "person_emails", "row_id": str(r["id"]), "column": "person_id",
         "from_id": str(merged), "was_primary": r["is_primary"]}
        for r in rows
    ]  # fmt: skip
    return moved, [r["email"] for r in rows]


@dataclass
class MergeResult:
    operation_id: UUID
    event: MergeEvent
    moved: list[dict[str, Any]] = field(default_factory=list)


async def merge_records(
    conn: Connection,
    ctx: OrgContext,
    entity_type: str,
    survivor_id: UUID,
    merged_id: UUID,
    *,
    field_choices: Mapping[str, str],
    expected_updated_at: Mapping[UUID, datetime],
    confirm_different_org_numbers: bool = False,
) -> MergeResult:
    require_rights(ctx)
    if survivor_id == merged_id:
        raise ApiError(422, "same_record")
    table = table_for(entity_type)
    rows = await lock_rows(conn, ctx, entity_type, [survivor_id, merged_id])
    survivor, merged = rows.get(survivor_id), rows.get(merged_id)
    if survivor is None or merged is None or not (_live(survivor) and _live(merged)):
        raise ApiError(404, "not_found")
    for record_id, row in ((survivor_id, survivor), (merged_id, merged)):
        if expected_updated_at.get(record_id) != row["updated_at"]:
            raise ApiError(409, "stale_write")
    fields = mergeable_fields(entity_type)
    for name, side in field_choices.items():
        if name not in fields or side not in ("survivor", "merged"):
            raise ApiError(422, "invalid_field", details={"field": name, "reason": "choice"})
    # Unchosen fields the survivor lacks take the merged record's value, and a contact's
    # opt-out (do_not_contact, objection) is never lost. Stored as explicit choices so an
    # undo can revert them.
    choices = dict(field_choices)
    for name in fields + list(PRIVACY_FIELDS if entity_type == "person" else ()):
        if name not in choices and _empty(survivor.get(name)) and not _empty(merged.get(name)):
            choices[name] = "merged"
    if entity_type == "person" and merged["do_not_contact"] and not survivor["do_not_contact"]:
        for name in PRIVACY_FIELDS:
            choices[name] = "merged"
    field_choices = choices
    if (
        entity_type == "company"
        and survivor["org_number"]
        and merged["org_number"]
        and survivor["org_number"] != merged["org_number"]
        and not confirm_different_org_numbers
    ):
        raise ApiError(409, "different_org_numbers")

    # 1. The merged record leaves first: marked, in the Papperskorg and without its unique
    #    keys (org.nr; kept in the snapshot), so the survivor can take them and duplicate
    #    checks never offer the merged record for restore.
    keys = sql.SQL(", org_number = null" if entity_type == "company" else "")
    await conn.execute(
        sql.SQL(
            "update {} set merged_into_id = %s, deleted_at = now(), deleted_by_user_id = %s,"
            " updated_by_user_id = %s{} where organization_id = %s and id = %s"
        ).format(sql.Identifier(table), keys),
        (survivor_id, ctx.user.id, ctx.user.id, ctx.org.id, merged_id),
    )
    # 2. The survivor takes the chosen fields and the custom values it lacks.
    taken = {
        name: merged[name]
        for name, side in field_choices.items()
        if side == "merged" and merged[name] != survivor[name]
    }
    custom = {**(merged.get("custom_fields") or {}), **(survivor.get("custom_fields") or {})}
    if custom != (survivor.get("custom_fields") or {}):
        taken["custom_fields"] = Jsonb(custom)
    if taken:
        await conn.execute(
            sql.SQL(
                "update {} set {}, updated_by_user_id = %s where organization_id = %s and id = %s"
            ).format(
                sql.Identifier(table),
                sql.SQL(", ").join(sql.SQL("{} = %s").format(sql.Identifier(n)) for n in taken),
            ),
            [*taken.values(), ctx.user.id, ctx.org.id, survivor_id],
        )
    # 3. Every relation moves to the survivor.
    moved: list[dict[str, Any]] = []
    emails: list[str] = []
    for relation in relations_for(entity_type):
        if relation.table == "person_emails":
            rows_moved, emails = await _move_emails(conn, ctx, survivor_id, merged_id)
            moved += rows_moved
        else:
            moved += await _move_relation(conn, ctx, relation, survivor_id, merged_id)

    cur = await conn.execute(
        "insert into merge_operations (organization_id, entity_type, survivor_id, merged_id,"
        " field_choices, survivor_snapshot, merged_snapshot, moved_relations,"
        " performed_by_user_id, created_by_user_id, updated_by_user_id)"
        " values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) returning id",
        (
            ctx.org.id,
            entity_type,
            survivor_id,
            merged_id,
            Jsonb(dict(field_choices)),
            Jsonb(survivor["_snapshot"]),
            Jsonb(merged["_snapshot"]),
            Jsonb(moved),
            ctx.user.id,
            ctx.user.id,
            ctx.user.id,
        ),
    )
    row = await cur.fetchone()
    if row is None:  # pragma: no cover - insert … returning
        raise ApiError(500, "insert_failed")
    await log_audit(
        conn,
        ctx,
        "record.merged",
        target=(entity_type, survivor_id),
        metadata={
            "merged_id": str(merged_id),
            "merge_operation_id": str(row["id"]),
            "fields_taken": sorted(k for k in taken if k != "custom_fields"),
        },
    )
    event = MergeEvent(ctx.org.id, entity_type, survivor_id, merged_id, tuple(emails))
    return MergeResult(row["id"], event, moved)


async def resolve_survivor(
    conn: Connection, org_id: UUID, entity_type: str, record_id: UUID
) -> UUID | None:
    """Where a merged record ended up (its chain followed, at most CHAIN_DEPTH steps);
    None when it was not merged."""
    table = sql.Identifier(table_for(entity_type))
    current, hops = record_id, 0
    while hops < CHAIN_DEPTH:
        cur = await conn.execute(
            sql.SQL("select merged_into_id from {} where organization_id = %s and id = %s").format(
                table
            ),
            (org_id, current),
        )
        row = await cur.fetchone()
        if row is None or row["merged_into_id"] is None:
            return None if current == record_id else current
        current, hops = row["merged_into_id"], hops + 1
    return current


async def merged_into_chain(
    conn: Connection, org_id: UUID, entity_type: str, survivor_id: UUID
) -> list[UUID]:
    """Every record whose merge chain ends at `survivor_id` (for its timeline)."""
    table = sql.Identifier(table_for(entity_type))
    found: list[UUID] = []
    frontier = [survivor_id]
    for _ in range(CHAIN_DEPTH):
        cur = await conn.execute(
            sql.SQL(
                "select id from {} where organization_id = %s and merged_into_id = any(%s)"
            ).format(table),
            (org_id, frontier),
        )
        frontier = [row["id"] for row in await cur.fetchall()]
        if not frontier:
            break
        found += frontier
    return found


async def scrub_merge_snapshots_for_record(
    conn: Connection, org_id: UUID, entity_type: str, record_id: UUID
) -> int:
    """GDPR erasure (#116): remove a record's data from merge snapshots; an undo is then
    refused. Returns how many operations were scrubbed."""
    cur = await conn.execute(
        "update merge_operations set survivor_snapshot = null, merged_snapshot = null,"
        " snapshots_scrubbed_at = now() where organization_id = %s and entity_type = %s"
        " and (survivor_id = %s or merged_id = %s) and snapshots_scrubbed_at is null",
        (org_id, entity_type, record_id, record_id),
    )
    return cur.rowcount
