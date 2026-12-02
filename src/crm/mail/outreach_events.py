"""Writing `sent` outreach events for email (#81) and what follows from one: the contact's
**Senast kontaktad** and outreach status. The table itself belongs to the follow-up
engine's migration (#87); reply events are #82.

Every function runs in the caller's transaction for one organization and names
`organization_id` in every statement.

The status rule uses the option **values**, not their labels: an organization may rename
"Ej kontaktad" and "Kontaktad" (#46), but the system options `not_contacted` and
`contacted` always exist. A contact moves to `contacted` only from `not_contacted`:
never down from "Har svarat" or any later status.
"""

from datetime import datetime
from typing import Any
from uuid import UUID

from crm.follow_ups import engine
from crm.mail.outreach_hooks import OutreachEvent, queue
from crm.privacy.activity import touch_contact_activity
from crm.tenant.tx import Connection

NOT_CONTACTED = "not_contacted"
CONTACTED = "contacted"
SUBJECT_LIMIT = 200


async def member_or_none(conn: Connection, org_id: UUID, user_id: UUID | None) -> UUID | None:
    """`user_id` when the user is (still) a member here; the event's user must be one."""
    if user_id is None:
        return None
    cur = await conn.execute(
        "select 1 from memberships where organization_id = %s and user_id = %s",
        (org_id, user_id),
    )
    return user_id if await cur.fetchone() else None


async def record_sent(
    conn: Connection,
    org_id: UUID,
    *,
    contact_id: UUID,
    recipient_role: str,
    occurred_at: datetime,
    source: str,
    user_id: UUID | None,
    actor_user_id: UUID | None,
    deal_id: UUID | None = None,
    email_message_id: UUID | None = None,
    email_draft_id: UUID | None = None,
    external_ref: str | None = None,
    thread_key: str | None = None,
    subject: str | None = None,
) -> UUID | None:
    """One `sent` event for a live contact, or None when the same send is already
    recorded for them (several detection paths find the same message) or the contact is
    gone. A `to` recipient becomes contacted; a Cc is only recorded."""
    cur = await conn.execute(
        "select company_id from people where organization_id = %s and id = %s"
        " and deleted_at is null",
        (org_id, contact_id),
    )
    contact = await cur.fetchone()
    if contact is None:
        return None
    member = await member_or_none(conn, org_id, user_id)
    cur = await conn.execute(
        "insert into outreach_events (organization_id, contact_id, company_id, deal_id,"
        " user_id, type, channel, recipient_role, occurred_at, source, email_message_id,"
        " email_draft_id, external_ref, thread_key, subject, created_by_user_id,"
        " updated_by_user_id)"
        " values (%s, %s, %s, %s, %s, 'sent', 'email', %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"
        " on conflict do nothing returning id",
        (
            org_id,
            contact_id,
            contact["company_id"],
            deal_id,
            member,
            recipient_role,
            occurred_at,
            source,
            email_message_id,
            email_draft_id,
            external_ref[:1000] if external_ref else None,
            thread_key[:1000] if thread_key else None,
            (" ".join(subject.split())[:SUBJECT_LIMIT] or None) if subject else None,
            actor_user_id,
            actor_user_id,
        ),
    )
    row = await cur.fetchone()
    if row is None:
        return None
    event_id: UUID = row["id"]
    if recipient_role == "to":
        await mark_contacted(conn, org_id, contact_id, occurred_at)
    # The follow-up engine applies the event in the same transaction (idempotent).
    await engine.apply_outreach_event(conn, org_id, event_id)
    queue(
        OutreachEvent(
            organization_id=org_id,
            event_id=event_id,
            contact_id=contact_id,
            type="sent",
            source=source,
            occurred_at=occurred_at,
            recipient_role=recipient_role,
            user_id=member,
            deal_id=deal_id,
            email_draft_id=email_draft_id,
        )
    )
    return event_id


async def mark_contacted(
    conn: Connection, org_id: UUID, contact_id: UUID, occurred_at: datetime
) -> dict[str, Any] | None:
    """`last_contacted_at` moves forward, and "Ej kontaktad" becomes "Kontaktad". The
    people table's history trigger records the status change with the transaction's
    actor."""
    cur = await conn.execute(
        "update people set"
        " last_contacted_at = greatest(coalesce(last_contacted_at, %s), %s),"
        " outreach_status_changed_at = case when outreach_status = %s then now()"
        "   else outreach_status_changed_at end,"
        " outreach_status = case when outreach_status = %s then %s else outreach_status end"
        " where organization_id = %s and id = %s and deleted_at is null"
        " returning id, outreach_status, last_contacted_at",
        (occurred_at, occurred_at, NOT_CONTACTED, NOT_CONTACTED, CONTACTED, org_id, contact_id),
    )
    row = await cur.fetchone()
    await touch_contact_activity(conn, org_id, contact_id)
    return row
