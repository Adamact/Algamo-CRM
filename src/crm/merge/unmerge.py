"""Undo a merge (#62) from its stored snapshots; history stays append-only.

    plan = await plan_unmerge(conn, ctx, operation_id)   # the preview
    result = await unmerge(conn, ctx, operation_id)

Available for 30 days, to the user who merged or, once that user has left the
organization, to an admin. Refused when the survivor has since been merged into another
record ("Ångra den senare sammanslagningen först"), is deleted, the operation was already
undone, or its snapshots were scrubbed by a GDPR erasure.

The merged record comes back (fields and unique keys from its snapshot; a key a third
record now uses stays off and is reported). Relation rows that still point at the survivor
point back; rows created after the merge stay. Survivor fields revert only where they
still hold the merge result; others are reported as conflicts and left alone.
"""

from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any
from uuid import UUID

from psycopg import sql
from psycopg.types.json import Jsonb

from crm.audit.service import log_audit
from crm.auth.permissions import can, forbidden
from crm.core import clock
from crm.core.errors import ApiError
from crm.merge.service import MergeEvent, lock_rows, mergeable_fields, require_rights, table_for
from crm.tenant.context import OrgContext
from crm.tenant.tx import Connection

UNDO_DAYS = 30


@dataclass
class UnmergePlan:
    operation: dict[str, Any]
    relations_back: dict[str, int] = field(default_factory=dict)
    relations_staying: dict[str, int] = field(default_factory=dict)
    field_conflicts: list[str] = field(default_factory=list)
    key_conflicts: list[str] = field(default_factory=list)
    revert_fields: dict[str, Any] = field(default_factory=dict)
    restore_fields: dict[str, Any] = field(default_factory=dict)


async def _operation(conn: Connection, ctx: OrgContext, operation_id: UUID) -> dict[str, Any]:
    cur = await conn.execute(
        "select * from merge_operations where organization_id = %s and id = %s for update",
        (ctx.org.id, operation_id),
    )
    row = await cur.fetchone()
    if row is None:
        raise ApiError(404, "not_found")
    return dict(row)


async def _may_undo(conn: Connection, ctx: OrgContext, op: dict[str, Any]) -> None:
    require_rights(ctx)
    if op["performed_by_user_id"] == ctx.user.id:
        return
    cur = await conn.execute(
        "select status from memberships where organization_id = %s and user_id = %s",
        (ctx.org.id, op["performed_by_user_id"]),
    )
    row = await cur.fetchone()
    left = row is None or row["status"] != "active"
    if not (left and can(ctx, "members.manage")):
        raise forbidden()


async def plan_unmerge(conn: Connection, ctx: OrgContext, operation_id: UUID) -> UnmergePlan:
    op = await _operation(conn, ctx, operation_id)
    await _may_undo(conn, ctx, op)
    if op["undone_at"] is not None:
        raise ApiError(409, "merge_already_undone")
    if op["snapshots_scrubbed_at"] is not None:
        raise ApiError(409, "merge_snapshots_scrubbed")
    if op["performed_at"] < clock.now() - timedelta(days=UNDO_DAYS):
        raise ApiError(409, "merge_undo_expired")
    entity_type = op["entity_type"]
    rows = await lock_rows(conn, ctx, entity_type, [op["survivor_id"], op["merged_id"]])
    survivor = rows.get(op["survivor_id"])
    merged = rows.get(op["merged_id"])
    if survivor is None or merged is None:
        raise ApiError(404, "not_found")
    if survivor["merged_into_id"] is not None:
        raise ApiError(409, "survivor_merged_later")
    if survivor["deleted_at"] is not None:
        raise ApiError(409, "survivor_deleted")
    if merged["merged_into_id"] != op["survivor_id"]:
        raise ApiError(409, "merge_changed")

    plan = UnmergePlan(op)
    before = op["survivor_snapshot"] or {}
    merged_snapshot = op["merged_snapshot"] or {}
    # Survivor fields that took the merged record's value: revert where unchanged since.
    for name, side in (op["field_choices"] or {}).items():
        if side != "merged" or before.get(name) == merged_snapshot.get(name):
            continue
        current = survivor["_snapshot"].get(name)
        if current == merged_snapshot.get(name):
            plan.revert_fields[name] = before.get(name)
        else:
            plan.field_conflicts.append(name)
    # Custom values the survivor got from the merged record: drop where unchanged.
    custom_now = dict(survivor.get("custom_fields") or {})
    custom_before = before.get("custom_fields") or {}
    added = {
        k: v
        for k, v in (merged_snapshot.get("custom_fields") or {}).items()
        if k not in custom_before
    }
    if added:
        reverted = {k: v for k, v in custom_now.items() if not (k in added and added[k] == v)}
        if reverted != custom_now:
            plan.revert_fields["custom_fields"] = reverted
    # The merged record's own fields come back from its snapshot.
    for name in mergeable_fields(entity_type):
        if name in merged_snapshot and merged["_snapshot"].get(name) != merged_snapshot[name]:
            plan.restore_fields[name] = merged_snapshot[name]
    if entity_type == "company" and merged_snapshot.get("org_number"):
        survivor_org = plan.revert_fields.get("org_number", survivor["org_number"])
        cur = await conn.execute(
            "select 1 from companies where organization_id = %s and org_number = %s"
            " and deleted_at is null and id <> %s",
            (ctx.org.id, merged_snapshot["org_number"], op["survivor_id"]),
        )
        taken_elsewhere = await cur.fetchone() is not None
        if taken_elsewhere or survivor_org == merged_snapshot["org_number"]:
            plan.key_conflicts.append("org_number")
            plan.restore_fields["org_number"] = None
    for entry in op["moved_relations"] or []:
        bucket = plan.relations_back
        if not entry.get("dropped"):
            cur = await conn.execute(
                sql.SQL("select {} as at from {} where organization_id = %s and id = %s").format(
                    sql.Identifier(entry["column"]), sql.Identifier(entry["table"])
                ),
                (ctx.org.id, entry["row_id"]),
            )
            row = await cur.fetchone()
            if row is None or str(row["at"]) != str(op["survivor_id"]):
                bucket = plan.relations_staying
        bucket[entry["table"]] = bucket.get(entry["table"], 0) + 1
    return plan


@dataclass
class UnmergeResult:
    plan: UnmergePlan
    event: MergeEvent


async def unmerge(conn: Connection, ctx: OrgContext, operation_id: UUID) -> UnmergeResult:
    plan = await plan_unmerge(conn, ctx, operation_id)
    op = plan.operation
    entity_type = op["entity_type"]
    table = sql.Identifier(table_for(entity_type))
    survivor_id, merged_id = op["survivor_id"], op["merged_id"]

    # 1. The survivor gives back what it took (frees org.nr for the merged record).
    if plan.revert_fields:
        values = {k: Jsonb(v) if k == "custom_fields" else v for k, v in plan.revert_fields.items()}
        assignments = sql.SQL(", ").join(
            sql.SQL("{} = %s").format(sql.Identifier(k)) for k in values
        )
        await conn.execute(
            sql.SQL(
                "update {} set {}, updated_by_user_id = %s where organization_id = %s and id = %s"
            ).format(table, assignments),
            [*values.values(), ctx.user.id, ctx.org.id, survivor_id],
        )
    # 2. The merged record comes back.
    restore = dict(plan.restore_fields)
    assignments = [sql.SQL("{} = %s").format(sql.Identifier(k)) for k in restore]
    await conn.execute(
        sql.SQL(
            "update {} set merged_into_id = null, deleted_at = null, deleted_by_user_id = null,"
            " updated_by_user_id = %s{} where organization_id = %s and id = %s"
        ).format(table, sql.SQL("").join(sql.SQL(", ") + a for a in assignments)),
        [ctx.user.id, *restore.values(), ctx.org.id, merged_id],
    )
    # 3. Relations that still point at the survivor point back; then the dropped
    #    duplicates return (they were re-pointed too, so they must point back first).
    entries = op["moved_relations"] or []
    ordered = [e for e in entries if not e.get("dropped")] + [
        e for e in entries if e.get("dropped")
    ]
    for entry in ordered:
        target = sql.Identifier(entry["table"])
        if entry.get("dropped"):
            await conn.execute(
                sql.SQL(
                    "update {} set deleted_at = null, deleted_by_user_id = null"
                    " where organization_id = %s and id = %s"
                ).format(target),
                (ctx.org.id, entry["row_id"]),
            )
            continue
        column = sql.Identifier(entry["column"])
        extra = sql.SQL("")
        params: list[Any] = [entry["from_id"]]
        if entry["table"] == "person_emails":
            extra = sql.SQL(", is_primary = %s")
            params.append(bool(entry.get("was_primary")))
        await conn.execute(
            sql.SQL(
                "update {t} set {c} = %s{extra} where organization_id = %s and id = %s and {c} = %s"
            ).format(t=target, c=column, extra=extra),
            [*params, ctx.org.id, entry["row_id"], survivor_id],
        )
    await conn.execute(
        "update merge_operations set undone_at = now(), undone_by_user_id = %s,"
        " updated_by_user_id = %s where organization_id = %s and id = %s",
        (ctx.user.id, ctx.user.id, ctx.org.id, op["id"]),
    )
    await log_audit(
        conn,
        ctx,
        "record.unmerged",
        target=(entity_type, survivor_id),
        metadata={"merged_id": str(merged_id), "merge_operation_id": str(op["id"])},
    )
    return UnmergeResult(
        plan, MergeEvent(ctx.org.id, entity_type, survivor_id, merged_id, undone=True)
    )


def plan_out(plan: UnmergePlan) -> dict[str, Any]:
    return {
        "operation_id": str(plan.operation["id"]),
        "entity_type": plan.operation["entity_type"],
        "survivor_id": str(plan.operation["survivor_id"]),
        "merged_id": str(plan.operation["merged_id"]),
        "relations_back": plan.relations_back,
        "relations_staying": plan.relations_staying,
        "field_conflicts": plan.field_conflicts,
        "key_conflicts": plan.key_conflicts,
    }


async def operations_into(
    conn: Connection, ctx: OrgContext, entity_type: str, record_id: UUID
) -> list[dict[str, Any]]:
    """ "Sammanslagna poster" (#63): the merges into `record_id`, newest first. `may_undo`
    mirrors `plan_unmerge`'s checks that need no locks (rights, 30 days, not undone, not
    scrubbed); the undo preview has the final word."""
    cur = await conn.execute(
        f"select id from {table_for(entity_type)}"  # noqa: S608 - a fixed table name
        " where organization_id = %s and id = %s",
        (ctx.org.id, record_id),
    )
    if await cur.fetchone() is None:
        raise ApiError(404, "not_found")
    cur = await conn.execute(
        "select o.*, u.display_name as performed_by_name,"
        " coalesce(nullif(trim(coalesce(p.first_name, '') || ' ' || coalesce(p.last_name, '')),"
        " ''), c.name) as merged_name,"
        " o.performed_at + make_interval(days => %s) as undo_until,"
        " coalesce(m.status = 'active', false) as performer_active"
        " from merge_operations o"
        " left join users u on u.id = o.performed_by_user_id"
        " left join memberships m on m.organization_id = o.organization_id"
        " and m.user_id = o.performed_by_user_id"
        " left join companies c on o.entity_type = 'company' and c.id = o.merged_id"
        " left join people p on o.entity_type = 'person' and p.id = o.merged_id"
        " where o.organization_id = %s and o.entity_type = %s and o.survivor_id = %s"
        " order by o.performed_at desc limit 50",
        (UNDO_DAYS, ctx.org.id, entity_type, record_id),
    )
    out = []
    for row in await cur.fetchall():
        mine = row["performed_by_user_id"] == ctx.user.id
        allowed = (
            can(ctx, "records.write")
            and can(ctx, "records.delete")
            and (mine or (not row["performer_active"] and can(ctx, "members.manage")))
        )
        open_ = (
            row["undone_at"] is None
            and row["snapshots_scrubbed_at"] is None
            and row["undo_until"] > clock.now()
        )
        out.append(
            {
                "id": str(row["id"]),
                "merged_id": str(row["merged_id"]),
                "merged_name": row["merged_name"],
                "performed_at": row["performed_at"].isoformat(),
                "performed_by_name": row["performed_by_name"],
                "undone_at": row["undone_at"].isoformat() if row["undone_at"] else None,
                "undo_until": row["undo_until"].isoformat(),
                "may_undo": bool(allowed and open_),
            }
        )
    return out
