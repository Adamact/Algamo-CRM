"""The follow-up engine (#87): outreach events in, follow-ups out.

When an outreach is made and no reply arrives within N working days, a follow-up falls
due. Each attempt that is made schedules the next one, up to the organization's maximum;
then a `final_review` asks a person to close or continue. A reply closes the sequence.
The engine only prepares work for people: it never sends and never schedules a send (R8).

No HTTP and no UI here. Every function runs in the caller's transaction (an `org_tx` or
`system_tx` for `org_id`), takes `org_id`, filters by it in every statement and refuses
ids of another organization with `NotInOrganization`. The history trigger records every
insert and update with the transaction's actor ("System" for a background job).

MAIL (#81, #82) inserts its events itself and then calls `apply_outreach_event`; manual
logging (#88) goes through `record_outreach_sent` / `record_reply`.

Concurrency: work on a contact is serialized with `pg_advisory_xact_lock` on a hash of
(organization, contact). With company scope the company lock is taken first, then the
contact lock, always in that order. The partial unique index
`follow_ups_open_automatic_key` is the backstop.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any
from uuid import UUID

from psycopg import sql

from crm.auth.permissions import permissions_for
from crm.calendar.dates import to_org_local_date
from crm.calendar.org_calendar import OrgCalendar, get_org_calendar
from crm.core import clock
from crm.follow_ups.events import ReplyReceived, emit_follow_up_changed, emit_reply_received
from crm.follow_ups.models import (
    AUTOMATIC_KINDS,
    CANCEL_RESOLUTIONS,
    EventClass,
    InvalidState,
    NotInOrganization,
    NotVoidable,
    event_class,
)
from crm.follow_ups.settings import FollowUpRules, get_follow_up_settings
from crm.tenant.tx import Connection

Row = dict[str, Any]
_AUTOMATIC = list(AUTOMATIC_KINDS)


def compute_due_date(
    trigger_occurred_at: datetime, attempt: int, rules: FollowUpRules, org_calendar: OrgCalendar
) -> date:
    """The due date of follow-up number `attempt` after an outreach at
    `trigger_occurred_at`: that many working days after the outreach's date in the
    organization's time zone. Pure, and the single place due dates are calculated."""
    if attempt < 1:
        raise ValueError("attempt must be at least 1")
    start = to_org_local_date(trigger_occurred_at, org_calendar.timezone)
    wait = rules.first_wait_working_days if attempt == 1 else rules.next_wait_working_days
    return org_calendar.calendar.add_working_days(start, wait)


# --- loading and locking ------------------------------------------------------------------


@dataclass(frozen=True)
class _Contact:
    id: UUID
    company_id: UUID | None
    owner_user_id: UUID | None
    do_not_contact: bool
    deleted: bool


async def _lock(conn: Connection, org_id: UUID, kind: str, record_id: UUID) -> None:
    await conn.execute(
        "select pg_advisory_xact_lock(hashtextextended(%s, 0))",
        (f"follow_up:{org_id}:{kind}:{record_id}",),
    )


async def _contact(conn: Connection, org_id: UUID, contact_id: UUID) -> _Contact:
    cur = await conn.execute(
        "select id, company_id, owner_user_id, do_not_contact, deleted_at from people"
        " where organization_id = %s and id = %s",
        (org_id, contact_id),
    )
    row = await cur.fetchone()
    if row is None:
        raise NotInOrganization("contact")
    return _Contact(
        row["id"],
        row["company_id"],
        row["owner_user_id"],
        row["do_not_contact"],
        row["deleted_at"] is not None,
    )


async def _deal_owner(conn: Connection, org_id: UUID, deal_id: UUID) -> UUID | None:
    cur = await conn.execute(
        "select owner_user_id from deals where organization_id = %s and id = %s",
        (org_id, deal_id),
    )
    row = await cur.fetchone()
    if row is None:
        raise NotInOrganization("deal")
    owner: UUID | None = row["owner_user_id"]
    return owner


async def _event(conn: Connection, org_id: UUID, event_id: UUID) -> Row:
    cur = await conn.execute(
        "select * from outreach_events where organization_id = %s and id = %s for update",
        (org_id, event_id),
    )
    row = await cur.fetchone()
    if row is None:
        raise NotInOrganization("outreach event")
    return dict(row)


async def _follow_up(conn: Connection, org_id: UUID, follow_up_id: UUID) -> Row:
    cur = await conn.execute(
        "select * from follow_ups where organization_id = %s and id = %s"
        " and deleted_at is null for update",
        (org_id, follow_up_id),
    )
    row = await cur.fetchone()
    if row is None:
        raise NotInOrganization("follow-up")
    return dict(row)


async def _open_automatic(conn: Connection, org_id: UUID, contact_id: UUID) -> Row | None:
    cur = await conn.execute(
        "select * from follow_ups where organization_id = %s and contact_id = %s"
        " and status = 'open' and kind = any(%s) and deleted_at is null for update",
        (org_id, contact_id, _AUTOMATIC),
    )
    row = await cur.fetchone()
    return dict(row) if row else None


async def _active_member(conn: Connection, org_id: UUID, user_id: UUID | None) -> bool:
    """An active member whose role can edit records: someone who can own a follow-up."""
    if user_id is None:
        return False
    cur = await conn.execute(
        "select role from memberships where organization_id = %s and user_id = %s"
        " and status = 'active'",
        (org_id, user_id),
    )
    row = await cur.fetchone()
    return row is not None and "records.write" in permissions_for(row["role"])


async def _longest_standing_admin(conn: Connection, org_id: UUID) -> UUID:
    cur = await conn.execute(
        "select user_id, role from memberships where organization_id = %s"
        " and status = 'active' order by joined_at, id",
        (org_id,),
    )
    for row in await cur.fetchall():
        if "members.manage" in permissions_for(row["role"]):
            admin: UUID = row["user_id"]
            return admin
    raise InvalidState("the organization has no active admin to own the follow-up")


async def _owner_for(
    conn: Connection, org_id: UUID, rules: FollowUpRules, event: Mapping[str, Any], who: _Contact
) -> UUID:
    """The first candidate who is an active member: the sender or the record's owner
    first (the organization's `default_owner`), then the other; an admin as a last resort."""
    deal_owner = await _deal_owner(conn, org_id, event["deal_id"]) if event["deal_id"] else None
    record_owners = [deal_owner, who.owner_user_id]
    sender = [event["user_id"]]
    order = sender + record_owners if rules.default_owner == "sender" else record_owners + sender
    for candidate in order:
        if await _active_member(conn, org_id, candidate):
            assert candidate is not None  # noqa: S101 - _active_member is False for None
            return candidate
    return await _longest_standing_admin(conn, org_id)


async def org_calendar_at(conn: Connection, org_id: UUID, instant: datetime) -> OrgCalendar:
    """The organization's calendar around `instant` (crm.follow_ups.recompute uses it too)."""
    # The organization's time zone is on the calendar; its date picks the range window.
    probe = await get_org_calendar(conn, org_id, instant.date())
    return await get_org_calendar(conn, org_id, to_org_local_date(instant, probe.timezone))


# --- writes -------------------------------------------------------------------------------


async def _close(
    conn: Connection,
    org_id: UUID,
    follow_up: Mapping[str, Any],
    status: str,
    resolution: str,
    actor_user_id: UUID | None,
) -> None:
    await conn.execute(
        "update follow_ups set status = %s, resolution = %s, completed_at = %s,"
        " completed_by_user_id = %s, updated_by_user_id = %s"
        " where organization_id = %s and id = %s and status = 'open'",
        (
            status,
            resolution,
            clock.now(),
            actor_user_id,
            actor_user_id,
            org_id,
            follow_up["id"],
        ),
    )
    await emit_follow_up_changed(conn, org_id, follow_up["contact_id"], follow_up["deal_id"])


async def _insert_follow_up(
    conn: Connection,
    org_id: UUID,
    *,
    contact_id: UUID | None,
    company_id: UUID | None,
    deal_id: UUID | None,
    owner_user_id: UUID,
    kind: str,
    attempt_number: int | None,
    due_date: date,
    trigger_event_id: UUID | None,
    actor_user_id: UUID | None,
    manually_rescheduled: bool = False,
) -> UUID:
    """`manually_rescheduled`: a member's action set the date, not the trigger event, so
    "Räkna om" leaves it alone (#397)."""
    cur = await conn.execute(
        "insert into follow_ups (organization_id, contact_id, company_id, deal_id,"
        " owner_user_id, kind, attempt_number, due_date, original_due_date, trigger_event_id,"
        " created_by_user_id, updated_by_user_id, manually_rescheduled)"
        " values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) returning id",
        (
            org_id,
            contact_id,
            company_id,
            deal_id,
            owner_user_id,
            kind,
            attempt_number,
            due_date,
            due_date,
            trigger_event_id,
            actor_user_id,
            actor_user_id,
            manually_rescheduled,
        ),
    )
    row = await cur.fetchone()
    assert row is not None  # noqa: S101 - insert ... returning always returns the row
    await emit_follow_up_changed(conn, org_id, contact_id, deal_id)
    created: UUID = row["id"]
    return created


async def _insert_event(
    conn: Connection,
    org_id: UUID,
    *,
    event_type: str,
    contact_id: UUID,
    deal_id: UUID | None,
    occurred_at: datetime,
    channel: str,
    source: str,
    recipient_role: str | None,
    subject: str | None,
    actor_user_id: UUID | None,
    fulfilled_follow_up_id: UUID | None,
) -> UUID:
    if occurred_at.tzinfo is None or occurred_at.utcoffset() is None:
        raise ValueError("occurred_at must be timezone-aware")
    who = await _contact(conn, org_id, contact_id)
    if deal_id is not None:
        await _deal_owner(conn, org_id, deal_id)
    if fulfilled_follow_up_id is not None:
        await _follow_up(conn, org_id, fulfilled_follow_up_id)
    sender = actor_user_id if await _is_member(conn, org_id, actor_user_id) else None
    cur = await conn.execute(
        "insert into outreach_events (organization_id, contact_id, company_id, deal_id,"
        " user_id, type, channel, recipient_role, occurred_at, source, subject,"
        " fulfilled_follow_up_id, created_by_user_id, updated_by_user_id)"
        " values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) returning id",
        (
            org_id,
            contact_id,
            who.company_id,
            deal_id,
            sender,
            event_type,
            channel,
            recipient_role,
            occurred_at,
            source,
            (subject or "").strip()[:200] or None,
            fulfilled_follow_up_id,
            actor_user_id,
            actor_user_id,
        ),
    )
    row = await cur.fetchone()
    assert row is not None  # noqa: S101 - insert ... returning always returns the row
    created: UUID = row["id"]
    return created


async def _is_member(conn: Connection, org_id: UUID, user_id: UUID | None) -> bool:
    if user_id is None:
        return False
    cur = await conn.execute(
        "select 1 from memberships where organization_id = %s and user_id = %s",
        (org_id, user_id),
    )
    return await cur.fetchone() is not None


# --- applying events ----------------------------------------------------------------------


async def apply_outreach_event(conn: Connection, org_id: UUID, event_id: UUID) -> None:
    """Apply one outreach event to the follow-ups. Idempotent: an event that has been
    applied, or that is voided, changes nothing."""
    cur = await conn.execute(
        "select contact_id, company_id from outreach_events where organization_id = %s and id = %s",
        (org_id, event_id),
    )
    peek = await cur.fetchone()
    if peek is None:
        raise NotInOrganization("outreach event")
    rules = (await get_follow_up_settings(conn, org_id)).rules
    who = await _contact(conn, org_id, peek["contact_id"])
    if rules.reply_scope == "company" and who.company_id is not None:
        await _lock(conn, org_id, "company", who.company_id)
    await _lock(conn, org_id, "contact", who.id)

    event = await _event(conn, org_id, event_id)
    if event["follow_up_processed_at"] is not None or event["voided_at"] is not None:
        return
    kind = event_class(event["type"])
    if kind is EventClass.SENT:
        await _apply_sent(conn, org_id, rules, event, who)
    elif kind is EventClass.REPLY:
        await _apply_reply(conn, org_id, rules, event, who)
    elif kind is EventClass.SIGNAL:
        await _apply_signal(conn, org_id, event)
    await conn.execute(
        "update outreach_events set follow_up_processed_at = %s"
        " where organization_id = %s and id = %s",
        (clock.now(), org_id, event_id),
    )


async def _later_reply_exists(
    conn: Connection, org_id: UUID, rules: FollowUpRules, event: Mapping[str, Any], who: _Contact
) -> bool:
    company = who.company_id if rules.reply_scope == "company" else None
    cur = await conn.execute(
        "select 1 from outreach_events e where e.organization_id = %(org)s"
        " and e.type = 'reply' and e.voided_at is null and e.occurred_at > %(at)s"
        " and (e.contact_id = %(contact)s or (%(company)s::uuid is not null and e.contact_id in"
        " (select p.id from people p where p.organization_id = %(org)s"
        " and p.company_id = %(company)s))) limit 1",
        {"org": org_id, "at": event["occurred_at"], "contact": who.id, "company": company},
    )
    return await cur.fetchone() is not None


async def _apply_sent(
    conn: Connection, org_id: UUID, rules: FollowUpRules, event: Row, who: _Contact
) -> None:
    # 1. A Cc recipient is recorded, but no sequence changes.
    if event["recipient_role"] == "cc":
        return
    # 2. A send that is processed late, after the answer already came, starts nothing.
    if await _later_reply_exists(conn, org_id, rules, event, who):
        return
    # 3. The outreach answers the open automatic follow-up; the next attempt follows it.
    previous = await _open_automatic(conn, org_id, who.id)
    attempt = 1
    if previous is not None:
        attempt = (previous["attempt_number"] or 0) + 1
        await _close(conn, org_id, previous, "done", "sent", event["user_id"])
        if event["fulfilled_follow_up_id"] is None:
            await conn.execute(
                "update outreach_events set fulfilled_follow_up_id = %s"
                " where organization_id = %s and id = %s",
                (previous["id"], org_id, event["id"]),
            )
    # 3b. A send prepared for another open follow-up of the contact (a manual one, a draft
    # opened from the queue: #92) answers that one too.
    fulfilled = event["fulfilled_follow_up_id"]
    if fulfilled is not None and (previous is None or fulfilled != previous["id"]):
        cur = await conn.execute(
            "select * from follow_ups where organization_id = %s and id = %s"
            " and contact_id = %s and status = 'open' and deleted_at is null for update",
            (org_id, fulfilled, who.id),
        )
        target = await cur.fetchone()
        if target is not None:
            await _close(conn, org_id, target, "done", "sent", event["user_id"])
    # 4. Nothing more when the organization, the contact or the kind of send says so.
    # Outlook (graph), IMAP (#126) and Gmail (#125) alike: noticed in the mailbox, without
    # a CRM draft.
    direct_from_mailbox = (
        event["source"] in ("graph", "imap", "gmail") and event["email_draft_id"] is None
    )
    if (
        not rules.auto_follow_up_enabled
        or who.do_not_contact
        or who.deleted
        or (direct_from_mailbox and rules.auto_create_for == "crm_outreach")
    ):
        return
    # 5. The next follow-up. A due date in the past (a late sync) simply shows as overdue.
    org_calendar = await org_calendar_at(conn, org_id, event["occurred_at"])
    await _insert_follow_up(
        conn,
        org_id,
        contact_id=who.id,
        company_id=who.company_id,
        deal_id=event["deal_id"],
        owner_user_id=await _owner_for(conn, org_id, rules, event, who),
        kind="final_review" if attempt > rules.max_attempts else "no_reply",
        attempt_number=attempt,
        due_date=compute_due_date(event["occurred_at"], attempt, rules, org_calendar),
        trigger_event_id=event["id"],
        actor_user_id=event["created_by_user_id"],
    )


async def _apply_reply(
    conn: Connection, org_id: UUID, rules: FollowUpRules, event: Row, who: _Contact
) -> None:
    """Close the open automatic follow-ups the reply answers: the contact's, and with
    company scope those of every contact now linked to the same company. A follow-up whose
    trigger is later than the reply stays, and so do manual follow-ups."""
    company = who.company_id if rules.reply_scope == "company" else None
    cur = await conn.execute(
        "select f.* from follow_ups f"
        " left join outreach_events t on t.organization_id = f.organization_id"
        " and t.id = f.trigger_event_id"
        " where f.organization_id = %(org)s and f.status = 'open' and f.kind = any(%(kinds)s)"
        " and f.deleted_at is null"
        " and (f.contact_id = %(contact)s or (%(company)s::uuid is not null and f.contact_id in"
        " (select p.id from people p where p.organization_id = %(org)s"
        " and p.company_id = %(company)s and p.deleted_at is null)))"
        " and (t.id is null or t.occurred_at <= %(at)s)"
        " order by f.id for update of f",
        {
            "org": org_id,
            "kinds": _AUTOMATIC,
            "contact": who.id,
            "company": company,
            "at": event["occurred_at"],
        },
    )
    for follow_up in await cur.fetchall():
        await _close(conn, org_id, follow_up, "replied", "replied", event["created_by_user_id"])
        await emit_reply_received(
            conn,
            ReplyReceived(
                org_id,
                follow_up["id"],
                follow_up["owner_user_id"],
                who.id,
                event_id=event["id"],
                actor_user_id=event["created_by_user_id"],
            ),
        )


async def _apply_signal(conn: Connection, org_id: UUID, event: Row) -> None:
    """An auto-reply or a bounce marks the open follow-up, which stays open."""
    follow_up = await _open_automatic(conn, org_id, event["contact_id"])
    if follow_up is None:
        return
    await conn.execute(
        "update follow_ups set last_signal = %s, last_signal_at = %s, updated_by_user_id = %s"
        " where organization_id = %s and id = %s",
        (event["type"], event["occurred_at"], event["created_by_user_id"], org_id, follow_up["id"]),
    )
    await emit_follow_up_changed(conn, org_id, follow_up["contact_id"], follow_up["deal_id"])


# --- recording outreach by hand -----------------------------------------------------------


async def record_outreach_sent(
    conn: Connection,
    org_id: UUID,
    *,
    contact_id: UUID,
    occurred_at: datetime,
    actor_user_id: UUID | None,
    deal_id: UUID | None = None,
    channel: str = "email",
    source: str = "manual",
    recipient_role: str = "to",
    subject: str | None = None,
    fulfilled_follow_up_id: UUID | None = None,
) -> UUID:
    """Record that the contact was reached out to (any channel) and apply it; returns the
    event id. The actor is the sender when they are a member of the organization."""
    event_id = await _insert_event(
        conn,
        org_id,
        event_type="sent",
        contact_id=contact_id,
        deal_id=deal_id,
        occurred_at=occurred_at,
        channel=channel,
        source=source,
        recipient_role=recipient_role,
        subject=subject,
        actor_user_id=actor_user_id,
        fulfilled_follow_up_id=fulfilled_follow_up_id,
    )
    await apply_outreach_event(conn, org_id, event_id)
    return event_id


async def record_reply(
    conn: Connection,
    org_id: UUID,
    *,
    contact_id: UUID,
    occurred_at: datetime,
    actor_user_id: UUID | None,
    deal_id: UUID | None = None,
    channel: str = "email",
    source: str = "manual",
    subject: str | None = None,
) -> UUID:
    """Record that the contact answered (any channel) and apply it; returns the event id."""
    event_id = await _insert_event(
        conn,
        org_id,
        event_type="reply",
        contact_id=contact_id,
        deal_id=deal_id,
        occurred_at=occurred_at,
        channel=channel,
        source=source,
        recipient_role=None,
        subject=subject,
        actor_user_id=actor_user_id,
        fulfilled_follow_up_id=None,
    )
    await apply_outreach_event(conn, org_id, event_id)
    return event_id


# --- the end of a sequence ----------------------------------------------------------------


async def _open_final_review(conn: Connection, org_id: UUID, follow_up_id: UUID) -> Row:
    follow_up = await _follow_up(conn, org_id, follow_up_id)
    if follow_up["contact_id"] is not None:
        await _lock(conn, org_id, "contact", follow_up["contact_id"])
        follow_up = await _follow_up(conn, org_id, follow_up_id)
    if follow_up["status"] != "open" or follow_up["kind"] != "final_review":
        raise InvalidState("not an open final review")
    return follow_up


async def close_sequence(
    conn: Connection, org_id: UUID, follow_up_id: UUID, actor_user_id: UUID | None
) -> None:
    """Close a final review: no reply came and the member stops following up."""
    follow_up = await _open_final_review(conn, org_id, follow_up_id)
    await _close(conn, org_id, follow_up, "done", "closed_no_reply", actor_user_id)


async def continue_sequence(
    conn: Connection, org_id: UUID, follow_up_id: UUID, actor_user_id: UUID | None
) -> UUID:
    """Close a final review and start the next attempt, due today; returns its id."""
    follow_up = await _open_final_review(conn, org_id, follow_up_id)
    await _close(conn, org_id, follow_up, "done", "manual_done", actor_user_id)
    org_calendar = await org_calendar_at(conn, org_id, clock.now())
    return await _insert_follow_up(
        conn,
        org_id,
        contact_id=follow_up["contact_id"],
        company_id=follow_up["company_id"],
        deal_id=follow_up["deal_id"],
        owner_user_id=follow_up["owner_user_id"],
        kind="no_reply",
        attempt_number=(follow_up["attempt_number"] or 0) + 1,
        due_date=to_org_local_date(clock.now(), org_calendar.timezone),
        trigger_event_id=follow_up["trigger_event_id"],
        actor_user_id=actor_user_id,
        manually_rescheduled=True,
    )


async def _cancel(
    conn: Connection,
    org_id: UUID,
    rows: Sequence[Mapping[str, Any]],
    resolution: str,
    actor_user_id: UUID | None,
) -> int:
    if resolution not in CANCEL_RESOLUTIONS:
        raise ValueError(f"{resolution!r} does not cancel a follow-up")
    for follow_up in rows:
        await _close(conn, org_id, follow_up, "cancelled", resolution, actor_user_id)
    return len(rows)


async def cancel_for_deal(
    conn: Connection,
    org_id: UUID,
    deal_id: UUID,
    resolution: str,
    actor_user_id: UUID | None = None,
) -> int:
    """Cancel the open automatic follow-ups of a deal: those linked to it and those whose
    trigger event carried it (the hook of #89 when a deal reaches a stop stage). Returns
    how many were cancelled."""
    await _deal_owner(conn, org_id, deal_id)
    cur = await conn.execute(
        "select f.* from follow_ups f"
        " left join outreach_events t on t.organization_id = f.organization_id"
        " and t.id = f.trigger_event_id"
        " where f.organization_id = %s and f.status = 'open' and f.kind = any(%s)"
        " and f.deleted_at is null and (f.deal_id = %s or t.deal_id = %s)"
        " order by f.id for update of f",
        (org_id, _AUTOMATIC, deal_id, deal_id),
    )
    return await _cancel(conn, org_id, await cur.fetchall(), resolution, actor_user_id)


async def cancel_for_contact(
    conn: Connection,
    org_id: UUID,
    contact_id: UUID,
    resolution: str,
    actor_user_id: UUID | None = None,
) -> int:
    """Cancel the contact's open automatic follow-ups (the hook of #89 when a contact is
    marked "Kontakta inte"). Returns how many were cancelled."""
    await _contact(conn, org_id, contact_id)
    await _lock(conn, org_id, "contact", contact_id)
    cur = await conn.execute(
        "select * from follow_ups where organization_id = %s and contact_id = %s"
        " and status = 'open' and kind = any(%s) and deleted_at is null"
        " order by id for update",
        (org_id, contact_id, _AUTOMATIC),
    )
    return await _cancel(conn, org_id, await cur.fetchall(), resolution, actor_user_id)


async def void_outreach_event(
    conn: Connection, org_id: UUID, event_id: UUID, actor_user_id: UUID, reason: str | None
) -> None:
    """Undo an outreach a member entered by hand. The event stays, marked voided, and is
    ignored from then on; a follow-up it created that is still open is cancelled. Events
    found by mailbox sync cannot be voided. Voiding twice changes nothing."""
    cur = await conn.execute(
        "select contact_id from outreach_events where organization_id = %s and id = %s",
        (org_id, event_id),
    )
    peek = await cur.fetchone()
    if peek is None:
        raise NotInOrganization("outreach event")
    # The same order as apply_outreach_event: the contact lock, then the event row.
    await _lock(conn, org_id, "contact", peek["contact_id"])
    event = await _event(conn, org_id, event_id)
    if event["source"] != "manual":
        raise NotVoidable("only manually entered outreach can be undone")
    if event["voided_at"] is not None:
        return
    await conn.execute(
        "update outreach_events set voided_at = %s, voided_by_user_id = %s, void_reason = %s,"
        " updated_by_user_id = %s where organization_id = %s and id = %s",
        (
            clock.now(),
            actor_user_id,
            (reason or "").strip()[:500] or None,
            actor_user_id,
            org_id,
            event_id,
        ),
    )
    cur = await conn.execute(
        "select * from follow_ups where organization_id = %s and trigger_event_id = %s"
        " and status = 'open' and deleted_at is null order by id for update",
        (org_id, event_id),
    )
    await _cancel(conn, org_id, await cur.fetchall(), "cancelled_by_user", actor_user_id)


# --- merge and erasure --------------------------------------------------------------------


async def _move_contact_rows(
    conn: Connection,
    org_id: UUID,
    table: str,
    from_contact_id: UUID,
    to_contact_id: UUID,
    actor_user_id: UUID | None,
) -> list[dict[str, Any]]:
    cur = await conn.execute(
        sql.SQL(
            "update {} set contact_id = %s, updated_by_user_id = %s"
            " where organization_id = %s and contact_id = %s returning id"
        ).format(sql.Identifier(table)),
        (to_contact_id, actor_user_id, org_id, from_contact_id),
    )
    return [
        {
            "table": table,
            "row_id": str(row["id"]),
            "column": "contact_id",
            "from_id": str(from_contact_id),
        }
        for row in await cur.fetchall()
    ]


async def reassign_follow_ups(
    conn: Connection,
    org_id: UUID,
    from_contact_id: UUID,
    to_contact_id: UUID,
    actor_user_id: UUID | None = None,
) -> list[dict[str, Any]]:
    """Move the follow-ups of `from_contact_id` to `to_contact_id`. At most one open
    automatic follow-up is kept, the one due first; the other is cancelled
    (`cancelled_by_user`). Returns the moved rows in the form the merge's undo log expects."""
    await _contact(conn, org_id, from_contact_id)
    await _contact(conn, org_id, to_contact_id)
    for contact_id in sorted((from_contact_id, to_contact_id)):
        await _lock(conn, org_id, "contact", contact_id)
    mine = await _open_automatic(conn, org_id, from_contact_id)
    theirs = await _open_automatic(conn, org_id, to_contact_id)
    if mine is not None and theirs is not None:
        later = max((mine, theirs), key=lambda f: (f["due_date"], f["created_at"], str(f["id"])))
        await _cancel(conn, org_id, [later], "cancelled_by_user", actor_user_id)
    moved = await _move_contact_rows(
        conn, org_id, "follow_ups", from_contact_id, to_contact_id, actor_user_id
    )
    await emit_follow_up_changed(conn, org_id, to_contact_id, None)
    await emit_follow_up_changed(conn, org_id, from_contact_id, None)
    return moved


async def reassign_contact(
    conn: Connection,
    org_id: UUID,
    from_contact_id: UUID,
    to_contact_id: UUID,
    actor_user_id: UUID | None = None,
) -> list[dict[str, Any]]:
    """Two duplicate contacts are merged (#62): the follow-ups (`reassign_follow_ups`) and
    the outreach events of `from_contact_id` move to `to_contact_id`. The merge service
    reaches the same two steps through the merge registry (crm.follow_ups.ownership)."""
    moved = await reassign_follow_ups(conn, org_id, from_contact_id, to_contact_id, actor_user_id)
    return moved + await _move_contact_rows(
        conn, org_id, "outreach_events", from_contact_id, to_contact_id, actor_user_id
    )


async def follow_up_data_for_contacts(
    conn: Connection, org_id: UUID, contact_ids: Sequence[UUID]
) -> tuple[list[UUID], list[UUID]]:
    """The ids of the follow-ups and of the outreach events of these contacts, for the
    erasure plan (#116)."""
    ids = list(contact_ids)
    cur = await conn.execute(
        "select id from follow_ups where organization_id = %s and contact_id = any(%s)",
        (org_id, ids),
    )
    follow_ups = [row["id"] for row in await cur.fetchall()]
    cur = await conn.execute(
        "select id from outreach_events where organization_id = %s and contact_id = any(%s)",
        (org_id, ids),
    )
    return follow_ups, [row["id"] for row in await cur.fetchall()]


async def erase_follow_up_data_for_contact(conn: Connection, org_id: UUID, contact_id: UUID) -> int:
    """Hard-delete the contact's follow-ups and outreach events. Only inside the GDPR
    erasure transaction (#116): `crm_gdpr_delete_rows` refuses without a begun erasure and
    redacts the rows' history first. Returns how many rows were deleted."""
    follow_ups, events = await follow_up_data_for_contacts(conn, org_id, [contact_id])
    deleted = 0
    for table, ids in (("follow_ups", follow_ups), ("outreach_events", events)):
        if not ids:
            continue
        cur = await conn.execute(
            "select crm_gdpr_delete_rows(%s::regclass, %s) as n", (f"public.{table}", ids)
        )
        row = await cur.fetchone()
        deleted += int(row["n"]) if row else 0
    return deleted
