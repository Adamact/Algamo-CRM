"""Replies, auto-replies and bounces (#82). The follow-up queue should chase only people
who have not answered, so every stored inbound message is classified and recorded as an
outreach event for the contact it concerns:

- **reply**: the contact wrote after our latest outreach to them; or somebody else (a
  colleague, an address the CRM does not know) answered in the same conversation as an
  outreach to the contact. With the organization's setting **Räkna alla senare mejl från
  kontakten som svar** turned off (`mail.count_any_message_as_reply`, default on), the
  contact's own message counts only in the outreach's conversation; elsewhere it is
  **received**. It counts whichever member's mailbox received it. The contact
  becomes **Har svarat** unless their status is already further along.
- **auto_reply** and **bounce**: recorded, flagged on the message, and never an answer.
  The follow-up stays open (the engine only notes the signal).
- **received**: a contact wrote without any earlier outreach. Recorded, nothing else.

The hook runs in the transaction that stored the message, for the organization that
stored it: a reply in a mailbox linked to organization A is only ever compared with A's
contacts and A's outreach. Re-ingesting a message records nothing new (the unique index
on `outreach_events`).

A reply the CRM did not see is logged by hand through the outreach log (#88), which
applies the same status rule (`crm.mail.outreach_events.mark_replied`).
"""

import logging
from datetime import datetime
from typing import Any
from uuid import UUID

from crm.core import clock
from crm.core.errors import ApiError
from crm.mail import outreach_events
from crm.mail.classify import classify
from crm.mail.ingest import hooks
from crm.mail.sync.settings import MailSettings
from crm.tenant.context import OrgContext
from crm.tenant.tx import Connection

logger = logging.getLogger("crm.mail.reply_detection")


def _sender(stored: hooks.StoredMessage) -> Any | None:
    """The From participant (the email header, not a member's role)."""
    for participant in stored.participants:
        header = participant.role
        if header == "from":
            return participant
    return None


async def _outreach_contacts(
    conn: Connection, org_id: UUID, conversation_id: str | None, before: datetime
) -> list[UUID]:
    """The contacts this conversation's outreach went to (To recipients first)."""
    if not conversation_id:
        return []
    cur = await conn.execute(
        "select contact_id, bool_or(recipient_role is distinct from 'cc') as direct"
        " from outreach_events"
        " where organization_id = %s and type = 'sent' and voided_at is null"
        " and thread_key = %s and occurred_at <= %s group by contact_id"
        " order by min(occurred_at), contact_id",
        (org_id, conversation_id, before),
    )
    rows = await cur.fetchall()
    to = [row["contact_id"] for row in rows if row["direct"]]
    return to or [row["contact_id"] for row in rows]


async def _has_earlier_outreach(
    conn: Connection, org_id: UUID, contact_id: UUID, before: datetime
) -> bool:
    cur = await conn.execute(
        "select 1 from outreach_events where organization_id = %s and contact_id = %s"
        " and type = 'sent' and voided_at is null and occurred_at <= %s limit 1",
        (org_id, contact_id, before),
    )
    return await cur.fetchone() is not None


async def count_any_message_as_reply(conn: Connection, org_id: UUID) -> bool:
    """The organization's setting **Räkna alla senare mejl från kontakten som svar**; on
    by default."""
    cur = await conn.execute(
        "select settings -> 'mail' ->> 'count_any_message_as_reply' as value"
        " from organizations where id = %s",
        (org_id,),
    )
    row = await cur.fetchone()
    if row is None or row["value"] is None:
        return MailSettings().count_any_message_as_reply
    return bool(row["value"] == "true")


async def _is_reply_from(
    conn: Connection, org_id: UUID, contact_id: UUID, thread: list[UUID], received_at: datetime
) -> bool:
    """The contact answers: in the outreach's conversation, or (the setting) any message
    after an outreach to them."""
    if contact_id in thread:
        return True
    return await count_any_message_as_reply(conn, org_id) and await _has_earlier_outreach(
        conn, org_id, contact_id, received_at
    )


async def on_message_stored(conn: Connection, stored: hooks.StoredMessage) -> None:
    """The post-ingest hook (#77) for inbound messages."""
    if stored.direction != "inbound":
        return
    sender = _sender(stored)
    if sender is not None and sender.member_user_id is not None:
        return  # a colleague's own mail is never a contact's reply
    org_id, message = stored.organization_id, stored.message
    received_at = message.received_at or message.sent_at or clock.now()
    kind = classify(message)
    sender_contact: UUID | None = sender.contact_id if sender is not None else None
    thread = await _outreach_contacts(conn, org_id, message.conversation_id, received_at)

    targets: list[UUID]
    if kind == "bounce":
        # A delivery report comes from a system address: it concerns whoever the
        # conversation's outreach went to.
        event_type, targets = "bounce", thread
    elif kind == "auto_reply":
        event_type = "auto_reply"
        targets = [sender_contact] if sender_contact else thread
    elif sender_contact is not None and await _is_reply_from(
        conn, org_id, sender_contact, thread, received_at
    ):
        event_type, targets = "reply", [sender_contact]
    elif thread and sender_contact not in thread:
        # A colleague or an unknown address answering in the outreach's conversation:
        # the reply counts for the contact we wrote to.
        event_type, targets = "reply", thread
    elif sender_contact is not None:
        event_type, targets = "received", [sender_contact]
    else:
        return

    if kind != "normal":
        flag = "is_bounce" if kind == "bounce" else "is_auto_reply"
        # `flag` is one of two fixed column names.
        query = {
            "is_bounce": "update email_messages set is_bounce = true"
            " where organization_id = %s and id = %s and not is_bounce",
            "is_auto_reply": "update email_messages set is_auto_reply = true"
            " where organization_id = %s and id = %s and not is_auto_reply",
        }[flag]
        await conn.execute(query, (org_id, stored.email_message_id))

    external_ref = message.internet_message_id or f"provider:{message.provider_message_id}"
    recorded = 0
    for contact_id in dict.fromkeys(targets):
        event_id = await outreach_events.record_inbound(
            conn,
            org_id,
            event_type=event_type,
            contact_id=contact_id,
            occurred_at=received_at,
            source=stored.outreach_source,
            user_id=stored.user_id,
            # History says "E-postsynk": no member did this.
            actor_user_id=None,
            email_message_id=stored.email_message_id,
            external_ref=external_ref,
            thread_key=message.conversation_id,
            subject=message.subject,
        )
        recorded += int(event_id is not None)
    if recorded:
        logger.info("inbound outreach event", extra={"type": event_type, "contacts": recorded})


hooks.register_post_ingest(on_message_stored)


_SUMMARY = """
select p.last_contacted_at, p.last_reply_at,
    (select max(e.occurred_at) from outreach_events e
      where e.organization_id = p.organization_id and e.contact_id = p.id
        and e.voided_at is null and e.type = 'bounce') as last_bounce_at,
    (select max(e.occurred_at) from outreach_events e
      where e.organization_id = p.organization_id and e.contact_id = p.id
        and e.voided_at is null and e.type = 'auto_reply') as last_auto_reply_at
from people p
where p.organization_id = %s and p.id = %s and p.deleted_at is null
"""


async def outreach_summary(conn: Connection, ctx: OrgContext, contact_id: UUID) -> dict[str, Any]:
    """What the contact page shows next to the name: whether the address bounced after
    the contact last answered (**E-postadressen studsade**)."""
    cur = await conn.execute(_SUMMARY, (ctx.org.id, contact_id))
    row = await cur.fetchone()
    if row is None:
        raise ApiError(404, "not_found")

    def iso(value: datetime | None) -> str | None:
        return value.isoformat() if value else None

    bounce, reply = row["last_bounce_at"], row["last_reply_at"]
    return {
        "last_contacted_at": iso(row["last_contacted_at"]),
        "last_reply_at": iso(reply),
        "last_bounce_at": iso(bounce),
        "last_auto_reply_at": iso(row["last_auto_reply_at"]),
        # A later answer from the contact shows the address works again.
        "bounced": bounce is not None and (reply is None or reply < bounce),
    }
