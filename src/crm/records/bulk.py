"""Bulk actions on record tables (#44): change owner, status, stage or tags, or delete,
for up to 2 000 records in one transaction.

    result = await run_bulk(conn, ctx, "company", ids, "set_owner", {"user_id": ...})

- All or nothing: the caller's org transaction; any error rolls every record back. Ids
  that are not live records of this organization fail the whole batch (404).
- Rows are locked in id order (no deadlocks with concurrent inline edits), updates are
  set-based where the rules allow, and records that already have the target value are
  skipped, so no empty history rows are written. The history trigger writes one row per
  record and changed field, all with the transaction's `tx_id`.
- The single-record rules apply: owners through crm.entities.ownership, options through
  `assert_active_option`, deal stages through `deals.move_deals` (#37 rules and hooks),
  deletes through the #21 soft delete.
- One audit entry `records.bulk_updated` (entity type, action, count, params, ids).
- The result carries `undo` items `{entity_type, id, field, previous, applied}`; sending
  them back as action `restore_values` sets `previous` again wherever the record still
  has `applied` and reports the others as `skipped`.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from psycopg import sql

from crm.audit.service import log_audit
from crm.auth.permissions import can, forbidden
from crm.core import clock
from crm.core.errors import ApiError
from crm.entities import soft_delete as trash
from crm.entities.ownership import can_own_records, set_owner
from crm.kunder import deals
from crm.kunder.options import assert_active_option
from crm.tenant.context import OrgContext
from crm.tenant.tx import Connection

MAX_RECORDS = 2_000

TABLES = {
    "company": "companies",
    "person": "people",
    "deal": "deals",
    "sponsor_obligation": "sponsor_obligations",
}
STATUS_FIELDS = {"company": "status", "person": "outreach_status", "sponsor_obligation": "status"}
# Fixed statuses (not the organization's options): Motprestationer (#50).
FIXED_STATUSES = {
    "sponsor_obligation": ("planned", "in_progress", "delivered", "cancelled"),
}
TAG_LINKS = {"company": ("company_tags", "company_id"), "person": ("person_tags", "person_id")}
ACTIONS = {
    "company": ("set_owner", "set_status", "add_tags", "remove_tags", "delete", "restore_values"),
    "person": ("set_owner", "set_status", "add_tags", "remove_tags", "delete", "restore_values"),
    "deal": ("set_owner", "move_stage", "delete", "restore_values"),
    "sponsor_obligation": ("set_owner", "set_status", "delete", "restore_values"),
}
UNDO_FIELDS = {
    "owner_user_id",
    "responsible_user_id",
    "status",
    "outreach_status",
    "stage_id",
    "tags",
}


def _owner_column(entity_type: str) -> str:
    """The entity's owner column (#30): owner_user_id, responsible_user_id (#50), …"""
    from crm.entities.registry import REGISTRY

    ownable = REGISTRY.get(entity_type).ownable
    return ownable.column if ownable is not None else "owner_user_id"


@dataclass
class BulkResult:
    matched: int
    updated: int = 0
    skipped: int = 0
    undo: list[dict[str, Any]] = field(default_factory=list)


def invalid(name: str, reason: str = "invalid") -> ApiError:
    return ApiError(422, "invalid_field", details={"field": name, "reason": reason})


def _uuid(value: Any, name: str) -> UUID | None:
    if value is None:
        return None
    try:
        return value if isinstance(value, UUID) else UUID(str(value))
    except ValueError:
        raise invalid(name) from None


def _uuids(value: Any, name: str) -> list[UUID]:
    if not isinstance(value, list) or not value or len(value) > 50:
        raise invalid(name)
    return [u for u in (_uuid(v, name) for v in value) if u is not None]


async def lock_live(
    conn: Connection, ctx: OrgContext, entity_type: str, ids: Sequence[UUID]
) -> list[UUID]:
    """The ids, locked in id order; 404 unless every one is a live record here."""
    wanted = sorted(set(ids), key=str)
    if len(wanted) > MAX_RECORDS:
        raise ApiError(400, "bulk_too_many", details={"max": MAX_RECORDS})
    cur = await conn.execute(
        sql.SQL(
            "select id from {} where organization_id = %s and id = any(%s)"
            " and deleted_at is null order by id for update"
        ).format(sql.Identifier(TABLES[entity_type])),
        (ctx.org.id, wanted),
    )
    found = [row["id"] for row in await cur.fetchall()]
    if len(found) != len(wanted):
        raise ApiError(404, "not_found")
    return found


async def _column(
    conn: Connection, ctx: OrgContext, entity_type: str, column: str, ids: Sequence[UUID]
) -> dict[UUID, Any]:
    cur = await conn.execute(
        sql.SQL(
            "select id, {} as value from {} where organization_id = %s and id = any(%s)"
        ).format(sql.Identifier(column), sql.Identifier(TABLES[entity_type])),
        (ctx.org.id, list(ids)),
    )
    return {row["id"]: row["value"] for row in await cur.fetchall()}


def _item(entity_type: str, record_id: UUID, name: str, previous: Any, applied: Any) -> dict:
    def out(value: Any) -> Any:
        if isinstance(value, UUID):
            return str(value)
        if isinstance(value, list | set | tuple):
            return sorted(str(v) for v in value)
        return value

    return {
        "entity_type": entity_type,
        "id": str(record_id),
        "field": name,
        "previous": out(previous),
        "applied": out(applied),
    }


# --- owner -----------------------------------------------------------------------------


async def _set_owner(
    conn: Connection,
    ctx: OrgContext,
    entity_type: str,
    ids: Sequence[UUID],
    owner: UUID | None,
    result: BulkResult,
) -> None:
    column = _owner_column(entity_type)
    before = await _column(conn, ctx, entity_type, column, ids)
    changing = [i for i in ids if before.get(i) != owner]
    if not changing:
        return
    result.updated += await set_owner(conn, ctx, entity_type, changing, owner)
    result.undo += [_item(entity_type, i, column, before[i], owner) for i in changing]


async def _related(conn: Connection, ctx: OrgContext, company_ids: Sequence[UUID]) -> dict:
    """The companies' live contacts and open deals, locked in id order."""
    cur = await conn.execute(
        "select id from people where organization_id = %s and company_id = any(%s)"
        " and deleted_at is null order by id for update",
        (ctx.org.id, list(company_ids)),
    )
    people = [row["id"] for row in await cur.fetchall()]
    cur = await conn.execute(
        "select d.id from deals d join pipeline_stages s"
        " on s.id = d.stage_id and s.organization_id = d.organization_id"
        " where d.organization_id = %s and d.company_id = any(%s) and d.deleted_at is null"
        " and s.category = 'open' order by d.id for update of d",
        (ctx.org.id, list(company_ids)),
    )
    return {"person": people, "deal": [row["id"] for row in await cur.fetchall()]}


# --- status ----------------------------------------------------------------------------


async def _set_status(
    conn: Connection,
    ctx: OrgContext,
    entity_type: str,
    ids: Sequence[UUID],
    value: str | None,
    result: BulkResult,
    *,
    check: bool = True,
) -> None:
    column = STATUS_FIELDS[entity_type]
    if value is None:
        raise invalid("value", "required")
    if entity_type in FIXED_STATUSES:
        if value not in FIXED_STATUSES[entity_type]:
            raise invalid("value")
    elif check:
        object_type = "company" if entity_type == "company" else "person"
        await assert_active_option(conn, ctx.org.id, object_type, column, value)
    before = await _column(conn, ctx, entity_type, column, ids)
    changing = [i for i in ids if before.get(i) != value]
    if not changing:
        return
    extra = sql.SQL("")
    params: list[Any] = [value, ctx.user.id]
    if entity_type == "person":
        extra = sql.SQL(", outreach_status_changed_at = %s")
        params.append(clock.now())
    elif entity_type == "sponsor_obligation":
        # Levererad carries its date (today, org time zone, unless already set); any other
        # status has none (#50).
        from crm.records.filters import org_zone

        extra = sql.SQL(
            ", delivered_at = case when %s = 'delivered' then coalesce(delivered_at, %s) end"
        )
        params += [value, clock.today(org_zone(ctx))]
    cur = await conn.execute(
        sql.SQL(
            "update {table} set {column} = %s, updated_by_user_id = %s{extra}"
            " where organization_id = %s and id = any(%s) and deleted_at is null"
        ).format(
            table=sql.Identifier(TABLES[entity_type]), column=sql.Identifier(column), extra=extra
        ),
        [*params, ctx.org.id, changing],
    )
    result.updated += cur.rowcount
    result.undo += [_item(entity_type, i, column, before[i], value) for i in changing]


# --- tags ------------------------------------------------------------------------------


async def _live_tags(conn: Connection, ctx: OrgContext, tag_ids: Sequence[UUID]) -> list[UUID]:
    cur = await conn.execute(
        "select id from tags where organization_id = %s and id = any(%s) and deleted_at is null",
        (ctx.org.id, list(tag_ids)),
    )
    found = [row["id"] for row in await cur.fetchall()]
    if len(found) != len(set(tag_ids)):
        raise invalid("tag_ids", "not_found")
    return found


async def _tag_sets(
    conn: Connection,
    ctx: OrgContext,
    entity_type: str,
    ids: Sequence[UUID],
    tag_ids: Sequence[UUID],
) -> dict[UUID, set[UUID]]:
    table, parent = TAG_LINKS[entity_type]
    cur = await conn.execute(
        sql.SQL(
            "select {parent} as parent, tag_id from {table} where organization_id = %s"
            " and {parent} = any(%s) and tag_id = any(%s) and deleted_at is null"
        ).format(table=sql.Identifier(table), parent=sql.Identifier(parent)),
        (ctx.org.id, list(ids), list(tag_ids)),
    )
    found: dict[UUID, set[UUID]] = {i: set() for i in ids}
    for row in await cur.fetchall():
        found[row["parent"]].add(row["tag_id"])
    return found


async def _link(
    conn: Connection,
    ctx: OrgContext,
    entity_type: str,
    pairs: Sequence[tuple[UUID, UUID]],
    *,
    present: bool,
) -> None:
    """Add (insert) or remove (soft-delete) tag links, set-based."""
    if not pairs:
        return
    table, parent = TAG_LINKS[entity_type]
    names = {"table": sql.Identifier(table), "parent": sql.Identifier(parent)}
    parents = [p for p, _ in pairs]
    tags = [t for _, t in pairs]
    if present:
        await conn.execute(
            sql.SQL(
                "insert into {table} (organization_id, {parent}, tag_id, created_by_user_id,"
                " updated_by_user_id)"
                " select %s, p, t, %s, %s from unnest(%s::uuid[], %s::uuid[]) as x(p, t)"
            ).format(**names),
            (ctx.org.id, ctx.user.id, ctx.user.id, parents, tags),
        )
    else:
        await conn.execute(
            sql.SQL(
                "update {table} l set deleted_at = now(), deleted_by_user_id = %s,"
                " updated_by_user_id = %s from unnest(%s::uuid[], %s::uuid[]) as x(p, t)"
                " where l.organization_id = %s and l.{parent} = x.p and l.tag_id = x.t"
                " and l.deleted_at is null"
            ).format(**names),
            (ctx.user.id, ctx.user.id, parents, tags, ctx.org.id),
        )


async def _change_tags(
    conn: Connection,
    ctx: OrgContext,
    entity_type: str,
    ids: Sequence[UUID],
    tag_ids: Sequence[UUID],
    *,
    add: bool,
    result: BulkResult,
) -> None:
    tags = await _live_tags(conn, ctx, tag_ids)
    before = await _tag_sets(conn, ctx, entity_type, ids, tags)
    pairs = []
    for record_id in ids:
        have = before[record_id]
        change = [t for t in tags if (t not in have) == add]
        if not change:
            continue
        pairs += [(record_id, t) for t in change]
        after = have | set(change) if add else have - set(change)
        result.undo.append(_item(entity_type, record_id, "tags", have, after))
        result.updated += 1
    await _link(conn, ctx, entity_type, pairs, present=add)


# --- undo ------------------------------------------------------------------------------


def _same(current: Any, expected: Any) -> bool:
    if isinstance(expected, list):
        return sorted(str(v) for v in current or []) == sorted(str(v) for v in expected)
    if current is None or expected is None:
        return current is None and expected is None
    return str(current) == str(expected)


async def _restore_values(
    conn: Connection,
    ctx: OrgContext,
    entity_type: str,
    items: Sequence[Mapping[str, Any]],
    result: BulkResult,
) -> None:
    """Set each item's `previous` where the record still has `applied` (Ångra)."""
    for item in items:
        kind = item.get("entity_type", entity_type)
        name = item.get("field")
        if kind not in TABLES or name not in UNDO_FIELDS:
            raise invalid("items")
        record_id = _uuid(item.get("id"), "items")
        assert record_id is not None  # noqa: S101 - _uuid only returns None for None
        try:
            [locked] = await lock_live(conn, ctx, kind, [record_id])
        except ApiError:
            result.skipped += 1
            continue
        previous, applied = item.get("previous"), item.get("applied")
        if name == "tags":
            if kind not in TAG_LINKS or not isinstance(previous, list):
                raise invalid("items")
            involved = [_uuid(v, "items") for v in {*previous, *(applied or [])}]
            tags = [t for t in involved if t is not None]
            current = (await _tag_sets(conn, ctx, kind, [locked], tags))[locked]
            if not _same(current, applied):
                result.skipped += 1
                continue
            wanted = {UUID(str(v)) for v in previous}
            await _link(conn, ctx, kind, [(locked, t) for t in wanted - current], present=True)
            await _link(conn, ctx, kind, [(locked, t) for t in current - wanted], present=False)
            result.updated += 1
            continue
        column = "stage_id" if name == "stage_id" else name
        current = (await _column(conn, ctx, kind, column, [locked])).get(locked)
        if not _same(current, applied):
            result.skipped += 1
            continue
        if name == _owner_column(kind):
            owner = _uuid(previous, "items")
            if owner is not None and not await can_own_records(conn, ctx, owner):
                result.skipped += 1
                continue
            result.updated += await set_owner(conn, ctx, kind, [locked], owner)
        elif name == "stage_id":
            stage = _uuid(previous, "items")
            if stage is None or kind != "deal":
                raise invalid("items")
            try:
                moved = await deals.move_deals(conn, ctx, [locked], stage, item.get("lost_reason"))
            except ApiError:
                result.skipped += 1  # the stage is gone
                continue
            result.updated += len(moved)
        else:
            if kind not in STATUS_FIELDS or STATUS_FIELDS[kind] != name:
                raise invalid("items")
            inner = BulkResult(matched=1)
            await _set_status(conn, ctx, kind, [locked], previous, inner, check=False)
            result.updated += inner.updated


# --- entry point -----------------------------------------------------------------------


async def run_bulk(
    conn: Connection,
    ctx: OrgContext,
    entity_type: str,
    ids: Sequence[UUID],
    action: str,
    params: Mapping[str, Any],
) -> BulkResult:
    if entity_type not in ACTIONS:
        raise ApiError(404, "not_found")
    if action not in ACTIONS[entity_type]:
        raise invalid("action")
    if action == "delete" and not can(ctx, "records.delete"):
        raise forbidden()
    if action == "restore_values":
        items = params.get("items")
        if not isinstance(items, list) or not items or len(items) > 3 * MAX_RECORDS:
            raise invalid("items")
        result = BulkResult(matched=len({str(i.get("id")) for i in items}))
        await _restore_values(conn, ctx, entity_type, items, result)
        await _audit(conn, ctx, entity_type, action, [], {}, result)
        return result

    locked = await lock_live(conn, ctx, entity_type, ids)
    result = BulkResult(matched=len(locked))
    audit_params: dict[str, Any] = {}
    if action == "set_owner":
        owner = _uuid(params.get("user_id"), "user_id")
        audit_params = {"user_id": str(owner) if owner else None}
        related = entity_type == "company" and bool(params.get("include_related"))
        if related:
            audit_params["include_related"] = True
            linked = await _related(conn, ctx, locked)
        await _set_owner(conn, ctx, entity_type, locked, owner, result)
        if related:
            for kind, linked_ids in linked.items():
                if linked_ids:
                    await _set_owner(conn, ctx, kind, linked_ids, owner, result)
    elif action == "set_status":
        value = params.get("value")
        if not isinstance(value, str):
            raise invalid("value", "required")
        audit_params = {"value": value}
        await _set_status(conn, ctx, entity_type, locked, value, result)
    elif action in ("add_tags", "remove_tags"):
        tags = _uuids(params.get("tag_ids"), "tag_ids")
        audit_params = {"tag_ids": [str(t) for t in tags]}
        await _change_tags(
            conn, ctx, entity_type, locked, tags, add=action == "add_tags", result=result
        )
    elif action == "move_stage":
        stage = _uuid(params.get("stage_id"), "stage_id")
        if stage is None:
            raise invalid("stage_id", "required")
        reason = params.get("lost_reason")
        if reason is not None and not isinstance(reason, str):
            raise invalid("lost_reason")
        audit_params = {"stage_id": str(stage)}
        moved = await deals.move_deals(conn, ctx, locked, stage, reason)
        result.updated = len(moved)
        result.undo = [
            {
                **_item("deal", m["id"], "stage_id", m["previous_stage_id"], stage),
                "lost_reason": m["previous_lost_reason"],
            }
            for m in moved
        ]
    elif action == "delete":
        result.updated = await trash.soft_delete(conn, ctx, entity_type, locked)
    await _audit(conn, ctx, entity_type, action, locked, audit_params, result)
    return result


async def _audit(
    conn: Connection,
    ctx: OrgContext,
    entity_type: str,
    action: str,
    ids: Sequence[UUID],
    params: Mapping[str, Any],
    result: BulkResult,
) -> None:
    await log_audit(
        conn,
        ctx,
        "records.bulk_updated",
        None,
        {
            "entity_type": entity_type,
            "action": action,
            "count": result.updated,
            "skipped": result.skipped,
            "params": dict(params),
            "ids": [str(i) for i in ids],
        },
    )
