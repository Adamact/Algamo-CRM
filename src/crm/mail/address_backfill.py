"""History backfill for a contact's addresses (#79).

When a contact is created or gets a new address (or someone presses **Hämta
e-posthistorik**), the CRM looks for older mail with that address in the mailboxes of the
organization's members: one worker job per member mailbox with an active, syncing link,
each with **that member's own token**. Found messages go through the normal ingestor
(#77, including exclusions #78) for that organization only, limited to its backfill
window.

Limits (Redis): one backfill per address per hour, at most 200 contacts per mailbox per
day; imports queue backfills like everything else, nothing calls Graph inline. Progress
for the page ("Hämtar e-posthistorik…", "{n} meddelanden hittades") is a small Redis hash.
"""

import json
from datetime import timedelta
from typing import Any
from uuid import UUID

from crm.core import clock
from crm.core.config import Settings
from crm.core.db import Database
from crm.mail import tokens
from crm.mail.ingest.ingestor import MailMessageIngestor
from crm.mail.ingest.normalize import normalize_address
from crm.mail.provider import MailProvider, ProviderContext, ProviderMessage
from crm.mail.sync.engine import active_links
from crm.mail.sync.ingest_port import SyncAccount
from crm.tenant.tx import Connection, set_context

ADDRESS_INTERVAL_SECONDS = 3600
MAILBOX_DAILY_LIMIT = 200
MAX_PAGES_PER_ADDRESS = 10
STATUS_TTL_SECONDS = 86_400


def status_key(person_id: UUID | str) -> str:
    return f"crm:mail-backfill:status:{person_id}"


def address_key(organization_id: UUID | str, address: str) -> str:
    # The address is hashed into the key name by Redis' own key space only; it never leaves
    # the server and expires within the hour.
    return f"crm:mail-backfill:addr:{organization_id}:{address}"


def mailbox_key(mail_account_id: UUID | str) -> str:
    return f"crm:mail-backfill:mbx:{mail_account_id}:{clock.now():%Y%m%d}"


async def _system_context(conn: Connection, organization_id: UUID) -> None:
    await set_context(
        conn, org_id=organization_id, user_id=None, actor_type="system", source="email-sync"
    )


async def contact_addresses(db: Database, organization_id: UUID, person_id: UUID) -> list[str]:
    async with db.transaction() as conn:
        await _system_context(conn, organization_id)
        cur = await conn.execute(
            "select pe.email from person_emails pe join people p"
            " on p.organization_id = pe.organization_id and p.id = pe.person_id"
            " where pe.organization_id = %s and pe.person_id = %s"
            " and pe.deleted_at is null and p.deleted_at is null",
            (organization_id, person_id),
        )
        return sorted({a for r in await cur.fetchall() if (a := normalize_address(r["email"]))})


async def member_mailboxes(db: Database, organization_id: UUID) -> list[tuple[UUID, UUID]]:
    """(mail_account_id, user_id) of every active, syncing Outlook mailbox link in the
    org. An IMAP mailbox (#126) has no search: its poll reads 30 days of headers."""
    async with db.transaction() as conn:
        await _system_context(conn, organization_id)
        cur = await conn.execute(
            "select mail_account_id, user_id from crm_mail_links_in_org()"
            " where sync_enabled and link_status = 'active' and account_status = 'active'"
            " and provider = 'microsoft'"
        )
        return [(r["mail_account_id"], r["user_id"]) for r in await cur.fetchall()]


async def plan_contact_backfill(
    db: Database, redis: Any, organization_id: UUID, person_id: UUID
) -> list[tuple[UUID, UUID]]:
    """Which member mailboxes to search for this contact now, within the limits. Records
    the progress hash; returns (mail_account_id, user_id) pairs to enqueue."""
    addresses = await contact_addresses(db, organization_id, person_id)
    fresh = [
        a
        for a in addresses
        if await redis.set(
            address_key(organization_id, a), "1", ex=ADDRESS_INTERVAL_SECONDS, nx=True
        )
    ]
    if not fresh:
        return []
    planned: list[tuple[UUID, UUID]] = []
    for mail_account_id, user_id in await member_mailboxes(db, organization_id):
        key = mailbox_key(mail_account_id)
        count = await redis.incr(key)
        await redis.expire(key, 2 * 86_400)
        if count > MAILBOX_DAILY_LIMIT:
            continue
        planned.append((mail_account_id, user_id))
    await redis.set(
        status_key(person_id),
        json.dumps(
            {"status": "running" if planned else "done", "pending": len(planned), "found": 0}
        ),
        ex=STATUS_TTL_SECONDS,
    )
    return planned


async def _record(redis: Any, person_id: UUID, found: int) -> None:
    raw = await redis.get(status_key(person_id))
    state = json.loads(raw) if raw else {"status": "running", "pending": 1, "found": 0}
    state["found"] = int(state.get("found", 0)) + found
    state["pending"] = max(int(state.get("pending", 1)) - 1, 0)
    if state["pending"] == 0:
        state["status"] = "done"
    await redis.set(status_key(person_id), json.dumps(state), ex=STATUS_TTL_SECONDS)


async def backfill_mailbox(
    db: Database,
    settings: Settings,
    provider: MailProvider,
    redis: Any,
    organization_id: UUID,
    person_id: UUID,
    mail_account_id: UUID,
    user_id: UUID,
) -> int:
    """Search one member's mailbox for the contact's addresses; returns messages stored."""
    account = SyncAccount(mail_account_id, user_id)
    stored = 0
    try:
        everywhere = await active_links(db, account)
        links = [link for link in everywhere if link.organization_id == organization_id]
        addresses = await contact_addresses(db, organization_id, person_id)
        if not links or not addresses:
            return 0
        token = await tokens.get_valid_access_token(
            db, settings, provider, user_id, mail_account_id
        )
        ctx = ProviderContext(str(mail_account_id), token)
        since = clock.now() - timedelta(days=links[0].backfill_days)
        ingestor = MailMessageIngestor(db)
        fetched: dict[str, ProviderMessage] = {}

        async def fetch_full(provider_message_id: str) -> ProviderMessage:
            if provider_message_id not in fetched:
                fetched[provider_message_id] = await provider.get_message(
                    ctx, provider_message_id, include_body=True, include_headers=True
                )
            return fetched[provider_message_id]

        for address in addresses:
            cursor: str | None = None
            for _ in range(MAX_PAGES_PER_ADDRESS):
                page = await provider.search_messages(ctx, address, cursor)
                recent = [
                    m
                    for m in page.messages
                    if (m.received_at or m.sent_at) is None or (m.received_at or m.sent_at) >= since
                ]
                if recent:
                    result = await ingestor.ingest(account, links, recent, fetch_full)
                    stored += result.stored
                if not (page.has_more and page.next_cursor) or len(recent) < len(page.messages):
                    break  # newest first: older pages are outside the window
                cursor = page.next_cursor
    except (tokens.MailReauthRequired, tokens.MailTokenUnavailable):
        stored = 0
    finally:
        await _record(redis, person_id, stored)
    return stored


async def read_status(redis: Any, person_id: UUID) -> dict[str, Any]:
    raw = await redis.get(status_key(person_id)) if redis is not None else None
    if not raw:
        return {"status": "idle", "found": 0}
    state = json.loads(raw)
    return {"status": state.get("status", "idle"), "found": int(state.get("found", 0))}
