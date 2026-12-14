"""Noticing that a person sent a prepared email (#81). The CRM creates drafts and never
sends them (R1), so it has to find out afterwards. Only then is the contact **Kontaktad**
and only then does the follow-up timer start.

Detection is layered, because Microsoft documents immutable ids only for sends made
through Graph, not from Outlook on the web, the desktop or the phone:

1. **Immutable id** (`check_created_drafts`, after each mailbox sync): the provider says
   the draft's message is no longer a draft. A 404 is only noted (`status_reason`
   `not_found`); the lifecycle job decides later.
2. **Sent Items** (`on_message_stored`, the post-ingest hook): a stored outbound message
   whose provider id, internetMessageId or `X-Algamo-CRM-Draft-Id` header is the draft's.
3. **Heuristic** (same hook; also covers .eml, mailto and copied drafts): an outbound
   message from the same member to the draft's recipient with the same normalized subject
   within seven days after the draft was prepared. When the member changed the subject
   in the mail program, the recipient alone decides, but only within two days and only
   when exactly one prepared draft to that recipient is waiting (`heuristic_recipient`).
4. **Manual** (`mark_sent_manually`): the member says so; works without any mailbox.

Whatever path finds it, `mark_draft_sent` does the same thing in one transaction: the
draft becomes `sent`, one `sent` event per To contact and one per Cc contact, the To
contact's **Senast kontaktad** and status. The unique indexes on `outreach_events` keep
several paths from recording the same send twice.

An outbound message to a contact that matches no draft was sent directly from Outlook: it
gets a `sent` event too (no draft), unless the organization turned
`count_direct_outlook_sends` off.

Everything is scoped to one organization: a message stored for organization A is only
ever compared with A's drafts and A's contacts.
"""

import logging
import re
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from crm.core import clock
from crm.core.config import Settings
from crm.core.db import Database
from crm.core.errors import ApiError
from crm.mail import outreach_events, tokens
from crm.mail.graph.client import GraphError
from crm.mail.ingest import hooks
from crm.mail.ingest.matcher import Participant
from crm.mail.mime import DRAFT_ID_HEADER
from crm.mail.outreach_hooks import after_commit
from crm.mail.provider import CreatedDraft, MailProvider, ProviderContext
from crm.mail.repo.accounts import mail_sync_tx
from crm.mail.sync.settings import MailSettings
from crm.privacy.contactability import mark_informed_if_linked
from crm.tenant.context import OrgContext
from crm.tenant.tx import Connection, set_context

logger = logging.getLogger("crm.mail.send_detection")

HEURISTIC_WINDOW = timedelta(days=7)
# A send to the draft's recipient with another subject: only this soon, and only when one
# draft is waiting, so an unrelated email does not mark the wrong draft sent.
RECIPIENT_WINDOW = timedelta(days=2)
# Drafts the immutable-id check still asks the provider about.
CHECK_WINDOW = timedelta(days=30)
CHECK_LIMIT = 50
MATCH_METHODS = (
    "immutable_id",
    "internet_message_id",
    "correlation_header",
    "heuristic",
    "heuristic_recipient",
    "manual",
)
_PREFIX = re.compile(r"^\s*((sv|re|vb|fw|fwd|vs|aw)\s*:\s*)+", re.IGNORECASE)
_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


_DRAFT = (
    "select * from email_drafts where organization_id = %s and deleted_at is null"
    " and status in ('created', 'sent') and "
)
_NEWEST = " order by created_at desc limit 1"
_DRAFT_BY_PROVIDER_ID = _DRAFT + "mail_account_id = %s and provider_message_id = %s" + _NEWEST
_DRAFT_BY_MESSAGE_ID = _DRAFT + "internet_message_id = %s" + _NEWEST
_DRAFT_BY_ID = _DRAFT + "id = %s" + _NEWEST


def normalize_subject(subject: str | None) -> str:
    """Reply and forward prefixes, whitespace and case do not matter."""
    text = _PREFIX.sub("", subject or "")
    return " ".join(text.split()).casefold()


async def count_direct_sends(conn: Connection, org_id: UUID) -> bool:
    """The organization's setting **Räkna även e-post som skickats direkt från Outlook
    (utan CRM-utkast)**; on by default."""
    cur = await conn.execute(
        "select settings -> 'mail' ->> 'count_direct_outlook_sends' as value"
        " from organizations where id = %s",
        (org_id,),
    )
    row = await cur.fetchone()
    if row is None or row["value"] is None:
        return MailSettings().count_direct_outlook_sends
    return bool(row["value"] == "true")


async def _cc_contacts(conn: Connection, org_id: UUID, addresses: list[str]) -> list[UUID]:
    if not addresses:
        return []
    cur = await conn.execute(
        "select distinct e.person_id from person_emails e join people p"
        " on p.id = e.person_id and p.organization_id = e.organization_id"
        " where e.organization_id = %s and e.email = any(%s)"
        " and e.deleted_at is null and p.deleted_at is null",
        (org_id, addresses),
    )
    return [row["person_id"] for row in await cur.fetchall()]


async def mark_draft_sent(
    conn: Connection,
    org_id: UUID,
    draft: dict[str, Any],
    *,
    sent_at: datetime,
    match_method: str,
    source: str,
    actor_user_id: UUID | None,
    email_message_id: UUID | None = None,
    external_ref: str | None = None,
    thread_key: str | None = None,
) -> dict[str, Any]:
    """The draft is `sent`, with its events. Idempotent: a draft that is already sent
    only gets the message link it was missing."""
    if draft["status"] == "sent":
        if email_message_id is not None and draft["sent_message_id"] is None:
            cur = await conn.execute(
                "update email_drafts set sent_message_id = %s, updated_by_user_id = %s"
                " where organization_id = %s and id = %s returning *",
                (email_message_id, actor_user_id, org_id, draft["id"]),
            )
            return await cur.fetchone() or draft
        return draft
    cur = await conn.execute(
        "update email_drafts set status = 'sent', status_reason = null, sent_at = %s,"
        " sent_message_id = %s, match_method = %s, updated_by_user_id = %s"
        " where organization_id = %s and id = %s and status <> 'sent' returning *",
        (sent_at, email_message_id, match_method, actor_user_id, org_id, draft["id"]),
    )
    updated = await cur.fetchone()
    if updated is None:  # another path was a moment faster
        return draft
    common = {
        "occurred_at": sent_at,
        "source": source,
        "user_id": draft["user_id"],
        "actor_user_id": actor_user_id,
        "deal_id": draft["deal_id"],
        "email_message_id": email_message_id,
        "email_draft_id": draft["id"],
        "external_ref": external_ref,
        "thread_key": thread_key,
        "subject": draft["subject"],
    }
    # A draft prepared for a follow-up (#92) fulfils it (#89).
    await outreach_events.record_sent(
        conn,
        org_id,
        contact_id=draft["contact_id"],
        recipient_role="to",
        fulfilled_follow_up_id=draft.get("follow_up_id"),
        **common,
    )
    for contact_id in await _cc_contacts(conn, org_id, list(draft["cc_addresses"])):
        if contact_id != draft["contact_id"]:
            await outreach_events.record_sent(
                conn, org_id, contact_id=contact_id, recipient_role="cc", **common
            )
    logger.info("draft sent", extra={"match_method": match_method})
    return updated


# --- paths 2 and 3: a stored outbound message ---------------------------------------------


def _draft_id_header(headers: dict[str, str] | None) -> str | None:
    for name, value in (headers or {}).items():
        if name.lower() == DRAFT_ID_HEADER.lower():
            candidate = value.strip().lower()
            return candidate if _UUID.fullmatch(candidate) else None
    return None


def _recipients(stored: hooks.StoredMessage, kind: str) -> list[Participant]:
    """The message's To or Cc participants (`kind`: the email header, not a member's role)."""
    found = []
    for participant in stored.participants:
        header = participant.role
        if header == kind:
            found.append(participant)
    return found


async def find_draft(
    conn: Connection, stored: hooks.StoredMessage
) -> tuple[dict[str, Any], str] | None:
    """The draft of this organization that the stored outbound message is, and how it was
    recognised. Drafts already marked sent are found too, so the message can be linked."""
    org_id, message = stored.organization_id, stored.message

    async def one(query: str, *params: Any) -> dict[str, Any] | None:
        cur = await conn.execute(query.encode(), (org_id, *params))
        return await cur.fetchone()

    draft = await one(_DRAFT_BY_PROVIDER_ID, stored.mail_account_id, message.provider_message_id)
    if draft:
        return draft, "immutable_id"
    if message.internet_message_id:
        draft = await one(_DRAFT_BY_MESSAGE_ID, message.internet_message_id)
        if draft:
            return draft, "internet_message_id"
    header = _draft_id_header(message.headers)
    if header:
        draft = await one(_DRAFT_BY_ID, header)
        if draft:
            return draft, "correlation_header"
    sent_at = message.sent_at or message.received_at
    recipients = sorted({p.address for p in _recipients(stored, "to") if not p.member_user_id})
    subject = normalize_subject(message.subject)
    if sent_at is None or not recipients or not subject:
        return None
    cur = await conn.execute(
        "select * from email_drafts where organization_id = %s and deleted_at is null"
        " and status = 'created' and user_id = %s and to_addresses && %s::text[]"
        " and created_at <= %s and created_at >= %s order by created_at desc",
        (org_id, stored.user_id, recipients, sent_at, sent_at - HEURISTIC_WINDOW),
    )
    candidates = await cur.fetchall()
    for candidate in candidates:
        if normalize_subject(candidate["subject"]) == subject:
            return candidate, "heuristic"
    # The subject was edited in the mail program: the recipient alone, if unambiguous.
    recent = [c for c in candidates if c["created_at"] >= sent_at - RECIPIENT_WINDOW]
    if len(recent) == 1:
        return recent[0], "heuristic_recipient"
    return None


async def on_message_stored(conn: Connection, stored: hooks.StoredMessage) -> None:
    """The post-ingest hook (#77): runs in the transaction that stored the message, for
    the organization that stored it."""
    if stored.direction != "outbound":
        return
    org_id, message = stored.organization_id, stored.message
    sent_at = message.sent_at or message.received_at or clock.now()
    external_ref = message.internet_message_id or f"provider:{message.provider_message_id}"
    found = await find_draft(conn, stored)
    if found is not None:
        draft, method = found
        await mark_draft_sent(
            conn,
            org_id,
            draft,
            sent_at=sent_at,
            match_method=method,
            source=stored.outreach_source,
            actor_user_id=stored.user_id,
            email_message_id=stored.email_message_id,
            external_ref=external_ref,
            thread_key=message.conversation_id,
        )
        # The first outreach told the person how their data is used (#112). Only when the
        # sent body shows the notice link: an IMAP sent copy has no body (headers only,
        # #126), so an IMAP send never sets it; the IMAP card says so (docs/email/imap.md).
        await mark_informed_if_linked(conn, org_id, draft["contact_id"], message.body_text, sent_at)
        return
    if not await count_direct_sends(conn, org_id):
        return
    # Sent directly from Outlook, without a CRM draft.
    seen: set[UUID] = set()
    for recipient in ("to", "cc"):
        for participant in _recipients(stored, recipient):
            contact_id = participant.contact_id
            if contact_id is None or contact_id in seen:
                continue
            seen.add(contact_id)
            await outreach_events.record_sent(
                conn,
                org_id,
                contact_id=contact_id,
                recipient_role=recipient,
                occurred_at=sent_at,
                source=stored.outreach_source,
                user_id=stored.user_id,
                actor_user_id=stored.user_id,
                email_message_id=stored.email_message_id,
                external_ref=external_ref,
                thread_key=message.conversation_id,
                subject=message.subject,
            )


hooks.register_post_ingest(on_message_stored)


# --- path 1: the provider's own answer ----------------------------------------------------


async def check_created_drafts(
    db: Database,
    settings: Settings,
    provider: MailProvider,
    mail_account_id: UUID,
    user_id: UUID,
) -> dict[str, int]:
    """Ask the provider about the mailbox's drafts that are still `created`, in every
    organization the mailbox is linked to. Runs after a sync, so a message that reached
    Sent Items has already been matched (path 2) and is not asked about again."""
    counts = {"checked": 0, "sent": 0, "not_found": 0}
    since = clock.now() - CHECK_WINDOW
    async with mail_sync_tx(db, user_id) as conn:
        cur = await conn.execute("select crm_mail_link_orgs(%s) as org_id", (mail_account_id,))
        org_ids = [row["org_id"] for row in await cur.fetchall()]
    pending: list[tuple[UUID, dict[str, Any]]] = []
    for org_id in org_ids:
        async with mail_sync_tx(db, user_id) as conn:
            await set_context(
                conn, org_id=org_id, user_id=user_id, actor_type="system", source="email-sync"
            )
            cur = await conn.execute(
                "select * from email_drafts where organization_id = %s and mail_account_id = %s"
                " and status = 'created' and provider_message_id is not null"
                " and deleted_at is null and created_at >= %s order by created_at desc limit %s",
                (org_id, mail_account_id, since, CHECK_LIMIT),
            )
            pending += [(org_id, row) for row in await cur.fetchall()]
    if not pending:
        return counts
    try:
        token = await tokens.get_valid_access_token(
            db, settings, provider, user_id, mail_account_id
        )
    except (tokens.MailReauthRequired, tokens.MailTokenUnavailable):
        return counts
    provider_ctx = ProviderContext(str(mail_account_id), token)
    for org_id, draft in pending[:CHECK_LIMIT]:
        try:
            status = await provider.get_draft_status(
                provider_ctx, CreatedDraft(provider_message_id=draft["provider_message_id"])
            )
        except GraphError as error:
            logger.warning("draft status check failed", extra={"status": error.status})
            break
        except Exception:  # a timeout or a broken connection: the next sync asks again
            logger.warning("draft status check failed")
            break
        counts["checked"] += 1
        if status == "draft":
            continue
        async with after_commit(), mail_sync_tx(db, user_id) as conn:
            await set_context(
                conn, org_id=org_id, user_id=user_id, actor_type="system", source="email-sync"
            )
            cur = await conn.execute(
                "select * from email_drafts where organization_id = %s and id = %s for update",
                (org_id, draft["id"]),
            )
            current = await cur.fetchone()
            if current is None or current["status"] != "created":
                continue
            if status == "sent":
                await mark_draft_sent(
                    conn,
                    org_id,
                    current,
                    sent_at=clock.now(),
                    match_method="immutable_id",
                    source="graph",
                    actor_user_id=user_id,
                    external_ref=current["internet_message_id"],
                    thread_key=current["conversation_id"],
                )
                counts["sent"] += 1
            elif current["status_reason"] != "not_found":
                # Not treated as deleted yet: a desktop send can change the id, and the
                # Sent Items match may still come.
                await conn.execute(
                    "update email_drafts set status_reason = 'not_found',"
                    " updated_by_user_id = %s where organization_id = %s and id = %s",
                    (user_id, org_id, draft["id"]),
                )
                counts["not_found"] += 1
    logger.info("draft status checks", extra=counts)
    return counts


# --- path 4: the member says so -----------------------------------------------------------


async def mark_sent_manually(
    conn: Connection, ctx: OrgContext, draft_id: UUID, sent_at: datetime | None
) -> dict[str, Any]:
    """**Markera som skickat**: any member who can edit records, for any draft of the
    organization (drafts are CRM records). Works without a mailbox."""
    cur = await conn.execute(
        "select * from email_drafts where organization_id = %s and id = %s"
        " and deleted_at is null for update",
        (ctx.org.id, draft_id),
    )
    draft = await cur.fetchone()
    if draft is None:
        raise ApiError(404, "not_found")
    if draft["status"] == "sent":
        return draft
    now = clock.now()
    moment = sent_at or now
    if moment > now + timedelta(minutes=5) or moment < draft["created_at"] - timedelta(days=1):
        raise ApiError(422, "invalid_field", details={"field": "sent_at", "reason": "out_of_range"})
    return await mark_draft_sent(
        conn,
        ctx.org.id,
        draft,
        sent_at=moment,
        match_method="manual",
        source="manual",
        actor_user_id=ctx.user.id,
    )
