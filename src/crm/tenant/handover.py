"""Överlämning (#31): hand every record a member is responsible for over to a colleague.

Works on whatever the KUN and FUP epics register as ownable (#30): companies, contacts,
deals, follow-ups. One transaction with `source = 'handover'`, one UPDATE per entity type
on the ids the preview showed, so the history trigger writes owner changes the timeline
renders as "överlämnade ansvaret från A till B" (#22), and exactly one `member.handover`
audit row with the counts and the note.

- `handover.any` (owners, admins): any member's records; `handover.own` (members): only
  their own.
- The receiver must be an active member who can edit (not a Läsare, not deactivated) and
  not the giver.
- Records whose owner changed between the preview and the handover are skipped and
  reported, never overwritten; running the same handover again changes nothing.
- Records in the Papperskorg are included only on request.
"""

from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from psycopg import sql

from crm.audit.service import log_audit
from crm.auth.permissions import can, forbidden
from crm.core.errors import ApiError
from crm.entities.ownership import can_own_records, ownable_entity
from crm.entities.registry import REGISTRY, EntityType
from crm.tenant.context import OrgContext
from crm.tenant.hooks import run_handover_completed
from crm.tenant.tx import Connection

NOTE_MAX = 2000


@dataclass(frozen=True)
class PreviewType:
    entity_type: str
    label_key: str
    ids: list[UUID]


@dataclass
class HandoverSummary:
    from_user_id: UUID
    to_user_id: UUID
    # Changed records per entity type.
    counts: dict[str, int] = field(default_factory=dict)
    # Records that had changed owner since the preview (left alone).
    skipped: int = 0
    note: str | None = None

    @property
    def total(self) -> int:
        return sum(self.counts.values())


def check_permission(ctx: OrgContext, from_user_id: UUID) -> None:
    """Owners and admins hand over anyone's records; members only their own."""
    if can(ctx, "handover.any"):
        return
    if can(ctx, "handover.own") and from_user_id == ctx.user.id:
        return
    raise forbidden()


async def _require_member(conn: Connection, ctx: OrgContext, user_id: UUID) -> None:
    """404 for someone who never was a member here (another organization's user)."""
    cur = await conn.execute(
        "select 1 from memberships where organization_id = %s and user_id = %s",
        (ctx.org.id, user_id),
    )
    if await cur.fetchone() is None:
        raise ApiError(404, "not_found")


def _ownable() -> list[EntityType]:
    return [entity for entity in REGISTRY if entity.ownable is not None]


def _scope(entity: EntityType, include_deleted: bool) -> sql.Composable:
    scope = sql.SQL("")
    if entity.soft_deletable and not include_deleted:
        scope = sql.SQL(" and deleted_at is null")
    if entity.ownable is not None and entity.ownable.handover_condition:
        scope = scope + sql.SQL(" and ({})").format(
            sql.SQL(entity.ownable.handover_condition)  # type: ignore[arg-type]
        )
    return scope


async def preview(
    conn: Connection, ctx: OrgContext, from_user_id: UUID, *, include_deleted: bool = False
) -> list[PreviewType]:
    """Per ownable type: the ids `from_user_id` is responsible for in this organization."""
    # 404 first: another organization's user is not found here, whoever asks.
    await _require_member(conn, ctx, from_user_id)
    check_permission(ctx, from_user_id)
    result = []
    for entity in _ownable():
        assert entity.ownable is not None  # noqa: S101 - filtered above
        query = (
            sql.SQL("select id from {table} where organization_id = %s and {owner} = %s").format(
                table=sql.Identifier(entity.table), owner=sql.Identifier(entity.ownable.column)
            )
            + _scope(entity, include_deleted)
            + sql.SQL(" order by id")
        )
        cur = await conn.execute(query, (ctx.org.id, from_user_id))
        result.append(
            PreviewType(
                entity_type=entity.entity_type,
                label_key=entity.label_key,
                ids=[row["id"] for row in await cur.fetchall()],
            )
        )
    return result


async def hand_over(
    conn: Connection,
    ctx: OrgContext,
    *,
    from_user_id: UUID,
    to_user_id: UUID,
    records: dict[str, list[UUID]],
    include_deleted: bool = False,
    note: str | None = None,
) -> HandoverSummary:
    """Move the given records from `from_user_id` to `to_user_id`; run inside an
    `org_tx(ctx, source="handover")`."""
    await _require_member(conn, ctx, from_user_id)
    check_permission(ctx, from_user_id)
    if to_user_id == from_user_id:
        raise ApiError(422, "validation_error", details={"fields": {"to_user_id": "same_user"}})
    if not await can_own_records(conn, ctx, to_user_id):
        raise ApiError(422, "owner_not_assignable")
    note = (note or "").strip() or None
    if note and len(note) > NOTE_MAX:
        raise ApiError(422, "validation_error", details={"fields": {"note": "string_too_long"}})

    summary = HandoverSummary(from_user_id=from_user_id, to_user_id=to_user_id, note=note)
    for entity_type, ids in records.items():
        entity = ownable_entity(entity_type)
        assert entity.ownable is not None  # noqa: S101 - checked by ownable_entity
        unique = list(dict.fromkeys(ids))
        if not unique:
            continue
        query = sql.SQL(
            "update {table} set {owner} = %s, updated_by_user_id = %s"
            " where organization_id = %s and {owner} = %s and id = any(%s)"
        ).format(
            table=sql.Identifier(entity.table), owner=sql.Identifier(entity.ownable.column)
        ) + _scope(entity, include_deleted)
        cur = await conn.execute(query, (to_user_id, ctx.user.id, ctx.org.id, from_user_id, unique))
        summary.counts[entity_type] = cur.rowcount
        summary.skipped += len(unique) - cur.rowcount

    if summary.total == 0:
        return summary  # nothing moved (e.g. the same handover again): no audit row

    await log_audit(
        conn,
        ctx,
        "member.handover",
        metadata={
            "from_user_id": str(from_user_id),
            "to_user_id": str(to_user_id),
            "record_count": summary.total,
            "counts": summary.counts,
            "skipped": summary.skipped,
            "note": note,
        },
    )
    await run_handover_completed(conn, ctx, summary)
    return summary


async def latest_handovers_received(
    conn: Connection, ctx: OrgContext, user_ids: list[UUID]
) -> dict[UUID, dict[str, Any]]:
    """The latest `member.handover` each user received here ("Senaste överlämning")."""
    if not user_ids:
        return {}
    cur = await conn.execute(
        """
        select distinct on (metadata ->> 'to_user_id')
               (metadata ->> 'to_user_id')::uuid as user_id, occurred_at,
               metadata ->> 'from_user_id' as from_user_id, metadata ->> 'note' as note,
               (metadata ->> 'record_count')::int as record_count
        from audit_log
        where organization_id = %s and action = 'member.handover'
          and metadata ->> 'to_user_id' = any(%s)
        order by metadata ->> 'to_user_id', occurred_at desc
        """,
        (ctx.org.id, [str(u) for u in user_ids]),
    )
    return {row["user_id"]: row for row in await cur.fetchall()}
