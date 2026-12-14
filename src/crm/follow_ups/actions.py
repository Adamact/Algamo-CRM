"""What a member does with a follow-up (#91): snooze, skip, complete, mark as replied,
reassign, note, close or continue a final review, create or cancel a manual reminder.

Not every follow-up should be an email today: the contact said "hör av dig efter jul",
the member phoned instead, the answer came on LinkedIn. The actions make the follow-ups
reflect what happened. The CRM still never sends anything (R1, R8).

No HTTP here: every function runs in the caller's transaction for `org_id`, so the bulk
endpoint of the queue page (#90) can call them per row inside savepoints. Any active
member may act on any follow-up of the organization; the history trigger records who.

Every action returns an `ActionResult` with an **undo plan**: the compensating change,
as plain data. The API keeps it in Redis for a few seconds under a token
(crm.follow_ups.undo); `apply_undo` applies it. The client never sends the previous
state, and history is never deleted: an undo is one more change.

Concurrency: every mutation of an existing follow-up carries `expected_updated_at`; a
row that somebody else changed in the meantime raises `StaleFollowUp` and nothing is
written.
"""

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any
from uuid import UUID

import psycopg
from psycopg import sql

from crm.calendar.dates import to_org_local_date
from crm.calendar.working import WorkingCalendar
from crm.core import clock
from crm.follow_ups import engine
from crm.follow_ups.events import emit_follow_up_changed, emit_reassigned
from crm.follow_ups.models import AUTOMATIC_KINDS, EngineError, InvalidState, NotInOrganization
from crm.follow_ups.settings import get_follow_up_settings
from crm.tenant.tx import Connection

Row = dict[str, Any]

SNOOZE_PRESETS = ("tomorrow", "two_working_days", "next_week")
SKIP_MODES = ("next_attempt", "end_sequence")
CHANNELS = ("email", "phone", "linkedin", "other")
MAX_SNOOZE_DAYS = 365
NOTE_LIMIT = 2000
REASON_LIMIT = 500
# The columns an undo may put back; nothing else of a row is ever restored.
RESTORABLE = (
    "due_date",
    "manually_rescheduled",
    "snooze_count",
    "status",
    "resolution",
    "resolution_note",
    "completed_at",
    "completed_by_user_id",
    "owner_user_id",
)


class StaleFollowUp(EngineError):
    """Somebody else changed the follow-up after the caller read it."""


class InvalidAction(EngineError):
    """The request itself is wrong (a date out of range, an owner who is not a member).
    `code` is the API error code."""

    def __init__(self, code: str, **details: Any) -> None:
        super().__init__(code)
        self.code = code
        self.details = details


class UndoConflict(EngineError):
    """The undo cannot be applied any more (the contact has a new follow-up already)."""


@dataclass
class UndoPlan:
    """The compensating change of one action, as JSON-ready data."""

    action: str
    # Rows to put back: {"id": ..., "fields": {column: value}}.
    restore: list[dict[str, Any]] = field(default_factory=list)
    # Follow-ups the action created: cancelled by the undo.
    cancel: list[str] = field(default_factory=list)
    # Manual outreach events the action recorded: voided by the undo.
    void_events: list[str] = field(default_factory=list)

    def as_json(self) -> dict[str, Any]:
        return {
            "action": self.action,
            "restore": self.restore,
            "cancel": self.cancel,
            "void_events": self.void_events,
        }


@dataclass
class ActionResult:
    follow_up: Row
    undo: UndoPlan
    # The next attempt or the reminder the action created, if any.
    created: Row | None = None


def _json(value: Any) -> Any:
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, UUID):
        return str(value)
    return value


def _snapshot(row: Row, *columns: str) -> dict[str, Any]:
    return {"id": str(row["id"]), "fields": {c: _json(row[c]) for c in columns}}


_CLOSE_COLUMNS = ("status", "resolution", "resolution_note", "completed_at", "completed_by_user_id")


async def _load(
    conn: Connection, org_id: UUID, follow_up_id: UUID, expected_updated_at: datetime | None
) -> Row:
    """The follow-up, locked (the contact's lock first, as the engine does), and checked
    against the caller's `expected_updated_at`."""
    row = await engine._follow_up(conn, org_id, follow_up_id)
    if row["contact_id"] is not None:
        await engine._lock(conn, org_id, "contact", row["contact_id"])
        row = await engine._follow_up(conn, org_id, follow_up_id)
    if expected_updated_at is not None and row["updated_at"] != expected_updated_at:
        raise StaleFollowUp("the follow-up was changed by someone else")
    return row


def _require_open(row: Row) -> None:
    if row["status"] != "open":
        raise InvalidState("the follow-up is not open")


async def _reload(conn: Connection, org_id: UUID, follow_up_id: UUID) -> Row:
    cur = await conn.execute(
        "select * from follow_ups where organization_id = %s and id = %s",
        (org_id, follow_up_id),
    )
    row = await cur.fetchone()
    if row is None:
        raise NotInOrganization("follow-up")
    return dict(row)


async def _created_by_event(conn: Connection, org_id: UUID, event_id: UUID) -> Row | None:
    cur = await conn.execute(
        "select * from follow_ups where organization_id = %s and trigger_event_id = %s"
        " and status = 'open' and deleted_at is null order by created_at desc limit 1",
        (org_id, event_id),
    )
    row = await cur.fetchone()
    return dict(row) if row else None


def _reason(text: str | None) -> str | None:
    cleaned = " ".join((text or "").split())
    if len(cleaned) > REASON_LIMIT:
        raise InvalidAction("invalid_field", field="reason", reason="too_long")
    return cleaned or None


# --- snooze -------------------------------------------------------------------------------


def snooze_base(today: date, current_due: date | None) -> date:
    """The day the presets count from: today for an overdue or due-today follow-up, its due
    date for an upcoming one, so a preset never moves a follow-up earlier (#349)."""
    return max(today, current_due) if current_due is not None else today


def preset_date(calendar: WorkingCalendar, base: date, preset: str) -> date:
    """ "Imorgon" is the next working day after `base`, "Om 2 arbetsdagar" two working days
    after it, "Nästa vecka" the first working day of the ISO week after it."""
    if preset == "tomorrow":
        return calendar.next_working_day(base)
    if preset == "two_working_days":
        return calendar.add_working_days(base, 2)
    if preset == "next_week":
        monday = base + timedelta(days=7 - base.weekday())
        return monday if calendar.is_working_day(monday) else calendar.next_working_day(monday)
    raise InvalidAction("invalid_field", field="preset", reason="unknown")


def check_preset(preset: str) -> None:
    if preset not in SNOOZE_PRESETS:
        raise InvalidAction("invalid_field", field="preset", reason="unknown")


async def snooze_preset_dates(
    conn: Connection, org_id: UUID, current_due: date | None
) -> dict[str, date]:
    """Where each preset would move a follow-up due `current_due`, for the dialog."""
    org_calendar = await engine.org_calendar_at(conn, org_id, clock.now())
    today = to_org_local_date(clock.now(), org_calendar.timezone)
    base = snooze_base(today, current_due)
    return {preset: preset_date(org_calendar.calendar, base, preset) for preset in SNOOZE_PRESETS}


async def snooze_date(
    conn: Connection,
    org_id: UUID,
    *,
    preset: str | None,
    to: date | None,
    confirm_non_working: bool = False,
    current_due: date | None = None,
) -> date:
    """The date a snooze moves the follow-up to: a preset counted from `snooze_base` (so
    never earlier than `current_due`), or a picked date. A picked date may be a day off
    only when the member confirmed it."""
    org_calendar = await engine.org_calendar_at(conn, org_id, clock.now())
    calendar = org_calendar.calendar
    today = to_org_local_date(clock.now(), org_calendar.timezone)
    if preset is not None:
        return preset_date(calendar, snooze_base(today, current_due), preset)
    if to is None:
        raise InvalidAction("invalid_field", field="date", reason="required")
    if to < today:
        raise InvalidAction("invalid_field", field="date", reason="in_the_past")
    if to > today + timedelta(days=MAX_SNOOZE_DAYS):
        raise InvalidAction("invalid_field", field="date", reason="too_far_ahead")
    if not calendar.is_working_day(to) and not confirm_non_working:
        reason = calendar.reason_for_non_working(to)
        raise InvalidAction(
            "non_working_day",
            date=to.isoformat(),
            kind=reason.kind if reason else None,
            key=reason.key if reason else None,
            label=reason.label if reason else None,
        )
    return to


async def snooze(
    conn: Connection,
    org_id: UUID,
    follow_up_id: UUID,
    *,
    actor_user_id: UUID,
    expected_updated_at: datetime | None,
    preset: str | None = None,
    to: date | None = None,
    confirm_non_working: bool = False,
) -> ActionResult:
    """Move the due date. `original_due_date` stays, `snooze_count` grows, and the row is
    marked as rescheduled by hand, which keeps the recompute job (#88) away from it."""
    row = await _load(conn, org_id, follow_up_id, expected_updated_at)
    _require_open(row)
    due = await snooze_date(
        conn,
        org_id,
        preset=preset,
        to=to,
        confirm_non_working=confirm_non_working,
        current_due=row["due_date"],
    )
    undo = UndoPlan("snooze", [_snapshot(row, "due_date", "manually_rescheduled", "snooze_count")])
    await conn.execute(
        "update follow_ups set due_date = %s, manually_rescheduled = true,"
        " snooze_count = snooze_count + 1, needs_recompute = false, updated_by_user_id = %s"
        " where organization_id = %s and id = %s",
        (due, actor_user_id, org_id, follow_up_id),
    )
    await emit_follow_up_changed(conn, org_id, row["contact_id"], row["deal_id"])
    return ActionResult(await _reload(conn, org_id, follow_up_id), undo)


# --- skip ---------------------------------------------------------------------------------


async def _close(
    conn: Connection,
    org_id: UUID,
    row: Row,
    status: str,
    resolution: str,
    actor_user_id: UUID,
    reason: str | None = None,
) -> None:
    await engine._close(conn, org_id, row, status, resolution, actor_user_id)
    if reason is not None:
        await conn.execute(
            "update follow_ups set resolution_note = %s where organization_id = %s and id = %s",
            (reason, org_id, row["id"]),
        )


async def skip(
    conn: Connection,
    org_id: UUID,
    follow_up_id: UUID,
    *,
    actor_user_id: UUID,
    expected_updated_at: datetime | None,
    mode: str,
    reason: str | None = None,
) -> ActionResult:
    """Skip an automatic follow-up. `next_attempt`: this attempt is skipped and the next
    one falls due the organization's usual number of working days from today (a final
    review when the attempts are used up). `end_sequence`: no further follow-ups."""
    if mode not in SKIP_MODES:
        raise InvalidAction("invalid_field", field="mode", reason="unknown")
    row = await _load(conn, org_id, follow_up_id, expected_updated_at)
    _require_open(row)
    if row["kind"] not in AUTOMATIC_KINDS or row["contact_id"] is None:
        raise InvalidState("only an automatic follow-up can be skipped")
    undo = UndoPlan("skip", [_snapshot(row, *_CLOSE_COLUMNS)])
    await _close(conn, org_id, row, "skipped", "skipped", actor_user_id, _reason(reason))
    created: Row | None = None
    if mode == "next_attempt":
        rules = (await get_follow_up_settings(conn, org_id)).rules
        org_calendar = await engine.org_calendar_at(conn, org_id, clock.now())
        today = to_org_local_date(clock.now(), org_calendar.timezone)
        attempt = (row["attempt_number"] or 0) + 1
        created_id = await engine._insert_follow_up(
            conn,
            org_id,
            contact_id=row["contact_id"],
            company_id=row["company_id"],
            deal_id=row["deal_id"],
            owner_user_id=row["owner_user_id"],
            kind="final_review" if attempt > rules.max_attempts else "no_reply",
            attempt_number=attempt,
            due_date=org_calendar.calendar.add_working_days(today, rules.next_wait_working_days),
            trigger_event_id=row["trigger_event_id"],
            actor_user_id=actor_user_id,
            manually_rescheduled=True,
        )
        undo.cancel.append(str(created_id))
        created = await _reload(conn, org_id, created_id)
    return ActionResult(await _reload(conn, org_id, follow_up_id), undo, created)


# --- complete -----------------------------------------------------------------------------


async def complete(
    conn: Connection,
    org_id: UUID,
    follow_up_id: UUID,
    *,
    actor_user_id: UUID,
    expected_updated_at: datetime | None,
    channel: str | None = None,
    schedule_next: bool = True,
) -> ActionResult:
    """**Markera som klar**. An automatic follow-up with "Schemalägg nästa uppföljning":
    the member reached out themselves on `channel`; that is recorded as a manual outreach
    that fulfils this follow-up, so it counts as an attempt and the engine schedules the
    next one. Without it, and for a manual reminder, the row is simply done."""
    row = await _load(conn, org_id, follow_up_id, expected_updated_at)
    _require_open(row)
    if row["kind"] == "final_review":
        raise InvalidState("a final review is closed or continued, not completed")
    undo = UndoPlan("complete", [_snapshot(row, *_CLOSE_COLUMNS)])
    created: Row | None = None
    if row["kind"] == "no_reply" and schedule_next:
        if channel not in CHANNELS:
            raise InvalidAction("invalid_field", field="channel", reason="required")
        event_id = await engine.record_outreach_sent(
            conn,
            org_id,
            contact_id=row["contact_id"],
            deal_id=row["deal_id"],
            occurred_at=clock.now(),
            actor_user_id=actor_user_id,
            channel=channel,
            fulfilled_follow_up_id=follow_up_id,
        )
        undo.void_events.append(str(event_id))
        # The same status rule as any outreach (#81): Ej kontaktad -> Kontaktad.
        from crm.mail.outreach_events import mark_contacted

        await mark_contacted(conn, org_id, row["contact_id"], clock.now())
        created = await _created_by_event(conn, org_id, event_id)
        if created is not None:
            undo.cancel.append(str(created["id"]))
    else:
        await _close(conn, org_id, row, "done", "manual_done", actor_user_id)
    return ActionResult(await _reload(conn, org_id, follow_up_id), undo, created)


# --- replied ------------------------------------------------------------------------------


async def mark_replied(
    conn: Connection,
    org_id: UUID,
    follow_up_id: UUID,
    *,
    actor_user_id: UUID,
    expected_updated_at: datetime | None,
    channel: str = "email",
) -> ActionResult:
    """The contact answered: a manual reply is recorded and the engine closes the
    sequence (with company scope, the colleagues' too)."""
    if channel not in CHANNELS:
        raise InvalidAction("invalid_field", field="channel", reason="unknown")
    row = await _load(conn, org_id, follow_up_id, expected_updated_at)
    _require_open(row)
    if row["kind"] not in AUTOMATIC_KINDS or row["contact_id"] is None:
        raise InvalidState("only an automatic follow-up can be marked as replied")
    cur = await conn.execute(
        "select * from follow_ups where organization_id = %s and status = 'open'"
        " and kind = any(%s) and deleted_at is null"
        " and (contact_id = %s or (%s::uuid is not null and company_id = %s)) order by id",
        (org_id, list(AUTOMATIC_KINDS), row["contact_id"], row["company_id"], row["company_id"]),
    )
    open_before = [dict(r) for r in await cur.fetchall()]
    event_id = await engine.record_reply(
        conn,
        org_id,
        contact_id=row["contact_id"],
        deal_id=row["deal_id"],
        occurred_at=clock.now(),
        actor_user_id=actor_user_id,
        channel=channel,
    )
    from crm.mail.outreach_events import mark_replied as mark_contact_replied

    await mark_contact_replied(conn, org_id, row["contact_id"], clock.now())
    undo = UndoPlan("mark_replied", void_events=[str(event_id)])
    for before in open_before:
        after = await _reload(conn, org_id, before["id"])
        if after["status"] != "open":
            undo.restore.append(_snapshot(before, *_CLOSE_COLUMNS))
    current = await _reload(conn, org_id, follow_up_id)
    if current["status"] == "open":
        # The engine left it (its trigger is later than now, a clock quirk): close it.
        await _close(conn, org_id, row, "replied", "replied", actor_user_id)
        undo.restore.append(_snapshot(row, *_CLOSE_COLUMNS))
        current = await _reload(conn, org_id, follow_up_id)
    return ActionResult(current, undo)


# --- reassign, note -----------------------------------------------------------------------


async def reassign(
    conn: Connection,
    org_id: UUID,
    follow_up_id: UUID,
    *,
    actor_user_id: UUID,
    expected_updated_at: datetime | None,
    owner_user_id: UUID,
) -> ActionResult:
    """Hand the follow-up to another active member who can edit records."""
    row = await _load(conn, org_id, follow_up_id, expected_updated_at)
    _require_open(row)
    if not await engine._active_member(conn, org_id, owner_user_id):
        raise InvalidAction("invalid_field", field="owner_user_id", reason="not_an_active_member")
    undo = UndoPlan("reassign", [_snapshot(row, "owner_user_id")])
    if owner_user_id != row["owner_user_id"]:
        await conn.execute(
            "update follow_ups set owner_user_id = %s, updated_by_user_id = %s"
            " where organization_id = %s and id = %s",
            (owner_user_id, actor_user_id, org_id, follow_up_id),
        )
        await emit_follow_up_changed(conn, org_id, row["contact_id"], row["deal_id"])
        await emit_reassigned(
            conn, org_id, follow_up_id, row["owner_user_id"], owner_user_id, actor_user_id
        )
    return ActionResult(await _reload(conn, org_id, follow_up_id), undo)


async def set_note(
    conn: Connection,
    org_id: UUID,
    follow_up_id: UUID,
    *,
    actor_user_id: UUID,
    expected_updated_at: datetime | None,
    note: str | None,
) -> Row:
    row = await _load(conn, org_id, follow_up_id, expected_updated_at)
    text = (note or "").strip() or None
    if text is not None and len(text) > NOTE_LIMIT:
        raise InvalidAction("invalid_field", field="note", reason="too_long")
    if text != row["note"]:
        await conn.execute(
            "update follow_ups set note = %s, updated_by_user_id = %s"
            " where organization_id = %s and id = %s",
            (text, actor_user_id, org_id, follow_up_id),
        )
    return await _reload(conn, org_id, follow_up_id)


# --- the end of a sequence ----------------------------------------------------------------


async def close_sequence(
    conn: Connection,
    org_id: UUID,
    follow_up_id: UUID,
    *,
    actor_user_id: UUID,
    expected_updated_at: datetime | None,
) -> ActionResult:
    """**Avsluta, inget svar** on a final review."""
    row = await _load(conn, org_id, follow_up_id, expected_updated_at)
    undo = UndoPlan("close_sequence", [_snapshot(row, *_CLOSE_COLUMNS)])
    await engine.close_sequence(conn, org_id, follow_up_id, actor_user_id)
    return ActionResult(await _reload(conn, org_id, follow_up_id), undo)


async def continue_sequence(
    conn: Connection,
    org_id: UUID,
    follow_up_id: UUID,
    *,
    actor_user_id: UUID,
    expected_updated_at: datetime | None,
) -> ActionResult:
    """**Fortsätt följa upp** on a final review: one more attempt, due today."""
    row = await _load(conn, org_id, follow_up_id, expected_updated_at)
    undo = UndoPlan("continue_sequence", [_snapshot(row, *_CLOSE_COLUMNS)])
    created_id = await engine.continue_sequence(conn, org_id, follow_up_id, actor_user_id)
    undo.cancel.append(str(created_id))
    return ActionResult(
        await _reload(conn, org_id, follow_up_id), undo, await _reload(conn, org_id, created_id)
    )


# --- manual reminders ---------------------------------------------------------------------


async def create_manual(
    conn: Connection,
    org_id: UUID,
    *,
    actor_user_id: UUID | None,
    contact_id: UUID | None,
    deal_id: UUID | None,
    due_date: date,
    owner_user_id: UUID | None = None,
    note: str | None = None,
) -> ActionResult:
    """A reminder a member sets on a contact and/or a deal. It is never changed by the
    engine: outreach and replies leave manual follow-ups alone. `actor_user_id` is None
    for an integration (a website form, #123), which names the owner."""
    if contact_id is None and deal_id is None:
        raise InvalidAction("invalid_field", field="contact_id", reason="required")
    company_id: UUID | None = None
    if contact_id is not None:
        cur = await conn.execute(
            "select company_id from people where organization_id = %s and id = %s"
            " and deleted_at is null",
            (org_id, contact_id),
        )
        person = await cur.fetchone()
        if person is None:
            raise NotInOrganization("contact")
        company_id = person["company_id"]
    if deal_id is not None:
        cur = await conn.execute(
            "select company_id from deals where organization_id = %s and id = %s"
            " and deleted_at is null",
            (org_id, deal_id),
        )
        deal = await cur.fetchone()
        if deal is None:
            raise NotInOrganization("deal")
        company_id = company_id or deal["company_id"]
    owner = owner_user_id or actor_user_id
    if not await engine._active_member(conn, org_id, owner):
        raise InvalidAction("invalid_field", field="owner_user_id", reason="not_an_active_member")
    org_calendar = await engine.org_calendar_at(conn, org_id, clock.now())
    today = to_org_local_date(clock.now(), org_calendar.timezone)
    if due_date < today:
        raise InvalidAction("invalid_field", field="due_date", reason="in_the_past")
    if due_date > today + timedelta(days=MAX_SNOOZE_DAYS):
        raise InvalidAction("invalid_field", field="due_date", reason="too_far_ahead")
    text = (note or "").strip() or None
    if text is not None and len(text) > NOTE_LIMIT:
        raise InvalidAction("invalid_field", field="note", reason="too_long")
    created_id = await engine._insert_follow_up(
        conn,
        org_id,
        contact_id=contact_id,
        company_id=company_id,
        deal_id=deal_id,
        owner_user_id=owner,
        kind="manual",
        attempt_number=None,
        due_date=due_date,
        trigger_event_id=None,
        actor_user_id=actor_user_id,
    )
    if text is not None:
        await conn.execute(
            "update follow_ups set note = %s where organization_id = %s and id = %s",
            (text, org_id, created_id),
        )
    row = await _reload(conn, org_id, created_id)
    return ActionResult(row, UndoPlan("create", cancel=[str(created_id)]))


async def cancel(
    conn: Connection,
    org_id: UUID,
    follow_up_id: UUID,
    *,
    actor_user_id: UUID,
    expected_updated_at: datetime | None,
) -> ActionResult:
    """Remove a manual reminder (automatic follow-ups are skipped or closed instead)."""
    row = await _load(conn, org_id, follow_up_id, expected_updated_at)
    _require_open(row)
    if row["kind"] != "manual":
        raise InvalidState("only a manual reminder can be cancelled")
    undo = UndoPlan("cancel", [_snapshot(row, *_CLOSE_COLUMNS)])
    await _close(conn, org_id, row, "cancelled", "cancelled_by_user", actor_user_id)
    return ActionResult(await _reload(conn, org_id, follow_up_id), undo)


# --- undo ---------------------------------------------------------------------------------


def _column_value(column: str, value: Any) -> Any:
    if value is None:
        return None
    if column == "due_date":
        return date.fromisoformat(value)
    if column == "completed_at":
        return datetime.fromisoformat(value)
    if column in ("completed_by_user_id", "owner_user_id"):
        return UUID(value)
    return value


async def apply_undo(
    conn: Connection, org_id: UUID, plan: dict[str, Any], actor_user_id: UUID
) -> list[Row]:
    """Apply an undo plan in the caller's transaction: void the outreach the action
    recorded, cancel the follow-ups it created, then put the rows back. Raises
    `UndoConflict` when the contact has moved on (a new follow-up is open already).
    Returns the restored rows."""
    for event_id in plan.get("void_events", []):
        await engine.void_outreach_event(conn, org_id, UUID(event_id), actor_user_id, None)
    for follow_up_id in plan.get("cancel", []):
        created = await engine._follow_up(conn, org_id, UUID(follow_up_id))
        if created["status"] == "open":
            await engine._close(
                conn, org_id, created, "cancelled", "cancelled_by_user", actor_user_id
            )
    restored: list[Row] = []
    for entry in plan.get("restore", []):
        follow_up_id = UUID(entry["id"])
        fields = {c: v for c, v in entry["fields"].items() if c in RESTORABLE}
        if not fields:
            continue
        row = await engine._follow_up(conn, org_id, follow_up_id)
        assignments = sql.SQL(", ").join(
            sql.SQL("{} = %s").format(sql.Identifier(column)) for column in fields
        )
        try:
            async with conn.transaction():
                await conn.execute(
                    sql.SQL(
                        "update follow_ups set {}, updated_by_user_id = %s"
                        " where organization_id = %s and id = %s"
                    ).format(assignments),
                    (
                        *(_column_value(c, v) for c, v in fields.items()),
                        actor_user_id,
                        org_id,
                        follow_up_id,
                    ),
                )
        except psycopg.errors.UniqueViolation:
            raise UndoConflict("the contact already has another open follow-up") from None
        await emit_follow_up_changed(conn, org_id, row["contact_id"], row["deal_id"])
        restored.append(await _reload(conn, org_id, follow_up_id))
    return restored
