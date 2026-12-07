"""Keeping follow-up due dates right over time (#88): the work of the due-date job.

1. `apply_unprocessed_events`: the safety net for events the mailbox sync wrote but the
   engine never applied (a failed after-commit call, a worker restart).
2. `recompute_flagged`: after the calendar or the rules change (#86), an admin may choose
   "Ja, räkna om". `flag_for_recompute` marks the open automatic follow-ups with
   `needs_recompute` and one batch id; the job gives each its new date with the engine's
   `compute_due_date`, from its trigger event and the current rules and calendar.

A follow-up a member moved by hand (`manually_rescheduled`) never moves. Everything runs
in the caller's transaction for one organization; `run_for_org` takes a per-organization
advisory lock first, so overlapping runs wait for each other and apply nothing twice.
"""

from datetime import date
from typing import Any
from uuid import UUID, uuid4

from crm.audit.service import log_audit_as
from crm.core.logging import request_id_var
from crm.follow_ups import engine
from crm.follow_ups.events import emit_follow_up_changed
from crm.follow_ups.models import AUTOMATIC_KINDS
from crm.follow_ups.settings import get_follow_up_settings
from crm.tenant.tx import Connection

MAX_EVENTS_PER_RUN = 500
_AUTOMATIC = list(AUTOMATIC_KINDS)

# Open automatic follow-ups with the event that started them; `{extra}` narrows it.
_CANDIDATES = (
    "select f.id, f.contact_id, f.deal_id, f.attempt_number, f.due_date, t.occurred_at"
    " from follow_ups f join outreach_events t on t.organization_id = f.organization_id"
    " and t.id = f.trigger_event_id"
    " where f.organization_id = %s and f.status = 'open' and f.kind = any(%s)"
    " and f.deleted_at is null and not f.manually_rescheduled"
)


async def apply_unprocessed_events(conn: Connection, org_id: UUID) -> int:
    """Apply events nobody has applied yet, oldest first, at most MAX_EVENTS_PER_RUN."""
    cur = await conn.execute(
        "select id from outreach_events where organization_id = %s"
        " and follow_up_processed_at is null and voided_at is null"
        " order by occurred_at, id limit %s",
        (org_id, MAX_EVENTS_PER_RUN),
    )
    ids = [row["id"] for row in await cur.fetchall()]
    for event_id in ids:
        await engine.apply_outreach_event(conn, org_id, event_id)
    return len(ids)


async def _new_dates(
    conn: Connection, org_id: UUID, *, flagged_only: bool
) -> list[tuple[dict[str, Any], date]]:
    """(follow-up, the due date the current rules and calendar give it), where it differs."""
    rules = (await get_follow_up_settings(conn, org_id)).rules
    query = _CANDIDATES + (" and f.needs_recompute" if flagged_only else "") + " order by f.id"
    cur = await conn.execute(query.encode(), (org_id, _AUTOMATIC))
    changed = []
    calendars: dict[date, Any] = {}
    for row in await cur.fetchall():
        day = row["occurred_at"].date()
        if day not in calendars:
            calendars[day] = await engine.org_calendar_at(conn, org_id, row["occurred_at"])
        due = engine.compute_due_date(
            row["occurred_at"], row["attempt_number"] or 1, rules, calendars[day]
        )
        if due != row["due_date"]:
            changed.append((dict(row), due))
    return changed


async def preview_count(conn: Connection, org_id: UUID) -> int:
    """How many open automatic follow-ups would get a new date now."""
    return len(await _new_dates(conn, org_id, flagged_only=False))


async def flag_for_recompute(
    conn: Connection, org_id: UUID, actor_user_id: UUID | None
) -> tuple[UUID, int]:
    """Flag the follow-ups that would move; returns the batch id and how many."""
    batch_id = uuid4()
    ids = [row["id"] for row, _ in await _new_dates(conn, org_id, flagged_only=False)]
    if ids:
        await conn.execute(
            "update follow_ups set needs_recompute = true, recompute_batch_id = %s,"
            " updated_by_user_id = %s where organization_id = %s and id = any(%s)",
            (batch_id, actor_user_id, org_id, ids),
        )
    return batch_id, len(ids)


async def recompute_flagged(conn: Connection, org_id: UUID) -> dict[UUID | None, int]:
    """Move the flagged follow-ups and clear every flag; returns how many moved per batch.
    One audit entry per batch summarises it."""
    moved: dict[UUID | None, int] = {}
    cur = await conn.execute(
        "select distinct recompute_batch_id from follow_ups where organization_id = %s"
        " and needs_recompute",
        (org_id,),
    )
    batches = [row["recompute_batch_id"] for row in await cur.fetchall()]
    for row, due in await _new_dates(conn, org_id, flagged_only=True):
        cur = await conn.execute(
            "update follow_ups set due_date = %s, needs_recompute = false"
            " where organization_id = %s and id = %s and status = 'open' and needs_recompute"
            " returning recompute_batch_id",
            (due, org_id, row["id"]),
        )
        updated = await cur.fetchone()
        if updated is not None:
            batch = updated["recompute_batch_id"]
            moved[batch] = moved.get(batch, 0) + 1
            await emit_follow_up_changed(conn, org_id, row["contact_id"], row["deal_id"])
    # Flagged rows that keep their date, were closed meanwhile or were moved by hand.
    await conn.execute(
        "update follow_ups set needs_recompute = false where organization_id = %s"
        " and needs_recompute",
        (org_id,),
    )
    for batch in batches:
        await log_audit_as(
            conn,
            organization_id=org_id,
            actor_user_id=None,
            actor_type="system",
            request_id=request_id_var.get(),
            action="follow_up.recomputed",
            target=("organization", org_id),
            metadata={"batch_id": str(batch) if batch else None, "changed": moved.get(batch, 0)},
        )
    return moved


async def batch_status(conn: Connection, org_id: UUID, batch_id: UUID) -> dict[str, Any]:
    """For the dialog that waits for the job: done once the batch's audit entry exists."""
    cur = await conn.execute(
        "select metadata from audit_log where organization_id = %s"
        " and action = 'follow_up.recomputed' and metadata ->> 'batch_id' = %s"
        " order by occurred_at desc limit 1",
        (org_id, str(batch_id)),
    )
    row = await cur.fetchone()
    if row is None:
        return {"done": False, "changed": 0}
    return {"done": True, "changed": int(row["metadata"].get("changed", 0))}


async def run_for_org(conn: Connection, org_id: UUID) -> dict[str, int]:
    """One organization's run of the due-date job, in the caller's `system_tx`."""
    await conn.execute(
        "select pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"follow_up_job:{org_id}",)
    )
    applied = await apply_unprocessed_events(conn, org_id)
    moved = await recompute_flagged(conn, org_id)
    return {"events_applied": applied, "recomputed": sum(moved.values())}
