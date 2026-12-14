"""`MailMessageIngestor` (#77): the real `MessageIngestor` of the sync engine (#76).

For every message, for every organization the mailbox feeds, independently:

1. drafts are skipped (CRM drafts are #81);
2. a participant on the organization's exclusions skips it (#78), and so does a
   participant on its GDPR suppression list (#116: an erased person is never stored again);
3. it is **stored** when a participant who is not a member matched one of the
   organization's contacts or companies;
4. it is **stored** as a conversation continuation when it is inbound and its
   conversation already has an outbound message from this mailbox in this organization
   (replies from a new address, bounces from postmaster@); those participants get
   `matched_by = 'conversation'`;
5. otherwise **nothing** is written for that organization, not even metadata.

When at least one organization stores a message, its body and headers are fetched once.
Each organization's message, source and participants are written in its own
transaction with that organization in context; then the post-ingest hooks run (#81, #82).
Idempotent: a repeated page writes nothing new. Logs are counts only.
"""

import logging
from collections.abc import Sequence
from dataclasses import replace
from uuid import UUID

from crm.core.config import get_settings
from crm.core.db import Database
from crm.gdpr.suppression import suppressed_among
from crm.mail import exclusions as _exclusions  # noqa: F401 - registers is_excluded (#78)
from crm.mail import reply_detection as _reply_detection  # noqa: F401 - post-ingest hook (#82)
from crm.mail import send_detection as _send_detection  # noqa: F401 - post-ingest hook (#81)
from crm.mail.ingest import hooks
from crm.mail.ingest.matcher import OrgDirectory, Participant, all_addresses, is_relevant, match
from crm.mail.ingest.normalize import normalize_address
from crm.mail.outreach_hooks import after_commit
from crm.mail.provider import ProviderMessage
from crm.mail.repo import messages_internal as repo
from crm.mail.repo.accounts import mail_sync_tx
from crm.mail.sync.ingest_port import FetchFull, IngestResult, SyncAccount, SyncLink
from crm.tenant.tx import Connection, Source, set_context

# Where mail from others arrives (the provider's aliases, as sync and search name them).
RECEIVING_FOLDERS = frozenset({"inbox", "junkemail"})

logger = logging.getLogger("crm.mail.ingest")


async def _org_tx_context(
    conn: Connection, org_id: UUID, user_id: UUID, source: Source = "email-sync"
) -> None:
    """History says "E-postsynk", "IMAP-synk" for an IMAP mailbox (#126) or "Gmail-synk"
    for a Gmail one (#125)."""
    await set_context(conn, org_id=org_id, user_id=user_id, actor_type="system", source=source)


class MailMessageIngestor:
    def __init__(self, db: Database) -> None:
        self._db = db
        self._owner_addresses: dict[UUID, str | None] = {}

    async def _owner_address(self, account: SyncAccount) -> str | None:
        if account.mail_account_id not in self._owner_addresses:
            async with mail_sync_tx(self._db, account.user_id) as conn:
                cur = await conn.execute(
                    "select email_address from mail_accounts where id = %s and user_id = %s",
                    (account.mail_account_id, account.user_id),
                )
                row = await cur.fetchone()
            self._owner_addresses[account.mail_account_id] = (
                normalize_address(row["email_address"]) if row else None
            )
        return self._owner_addresses[account.mail_account_id]

    @staticmethod
    def direction(message: ProviderMessage, owner: str | None) -> str:
        """Sent items are outbound. So is the owner's own address as sender elsewhere (a
        sent message filed in another folder), but not in the folders mail arrives in:
        anyone can put the owner's address in From, and as outbound a forged message
        would show as the member's own and could mark a CRM draft as sent (security
        review 2026-12-12)."""
        if message.folder_id == "sentitems":
            return "outbound"
        sender = normalize_address(message.from_.address) if message.from_ else None
        if owner and sender == owner and message.folder_id not in RECEIVING_FOLDERS:
            return "outbound"
        return "inbound"

    async def _decide(
        self,
        account: SyncAccount,
        link: SyncLink,
        messages: list[ProviderMessage],
        owner: str | None,
    ) -> dict[str, tuple[str, list[Participant]]]:
        """For one organization: message id -> (direction, participants) of what it stores."""
        decided: dict[str, tuple[str, list[Participant]]] = {}
        async with mail_sync_tx(self._db, account.user_id) as conn:
            await _org_tx_context(
                conn, link.organization_id, account.user_id, account.history_source
            )
            page_addresses = all_addresses(messages)
            directory: OrgDirectory = await repo.load_directory(
                conn, link.organization_id, page_addresses
            )
            suppressed = await suppressed_among(
                conn, get_settings(), link.organization_id, page_addresses
            )
            for message in messages:
                matched = match(message, directory)
                addresses = [p.address for p in matched]
                if suppressed and suppressed & all_addresses([message]):
                    continue
                if await hooks.is_excluded(conn, link.organization_id, account.user_id, addresses):
                    continue
                direction = self.direction(message, owner)
                if is_relevant(matched):
                    decided[message.provider_message_id] = (direction, matched)
                elif direction == "inbound" and await repo.continues_conversation(
                    conn, link.organization_id, account.mail_account_id, message.conversation_id
                ):
                    thread = [
                        p
                        if p.member_user_id or p.matched_by
                        else replace(p, matched_by="conversation")
                        for p in matched
                    ]
                    decided[message.provider_message_id] = (direction, thread)
        return decided

    async def ingest(
        self,
        account: SyncAccount,
        links: Sequence[SyncLink],
        messages: Sequence[ProviderMessage],
        fetch_full: FetchFull,
    ) -> IngestResult:
        candidates = [m for m in messages if not m.is_draft]
        if not candidates or not links:
            return IngestResult(received=len(messages))
        owner = await self._owner_address(account)
        decisions = {
            link.organization_id: await self._decide(account, link, candidates, owner)
            for link in links
        }
        stored = 0
        for message in candidates:
            orgs = [
                org for org, decided in decisions.items() if message.provider_message_id in decided
            ]
            if not orgs:
                continue
            full = await fetch_full(message.provider_message_id)
            full = replace(full, folder_id=message.folder_id)
            for org_id in orgs:
                direction, matched = decisions[org_id][message.provider_message_id]
                # Outreach subscribers hear of it once this transaction has committed.
                async with after_commit(), mail_sync_tx(self._db, account.user_id) as conn:
                    await _org_tx_context(conn, org_id, account.user_id, account.history_source)
                    message_id, created = await repo.store(
                        conn,
                        org_id,
                        account.mail_account_id,
                        account.user_id,
                        full,
                        direction,
                        matched,
                    )
                    await hooks.run_post_ingest(
                        conn,
                        hooks.StoredMessage(
                            organization_id=org_id,
                            email_message_id=message_id,
                            mail_account_id=account.mail_account_id,
                            user_id=account.user_id,
                            created=created,
                            direction=direction,
                            message=full,
                            participants=tuple(matched),
                            provider=account.provider,
                        ),
                    )
                stored += int(created)
        logger.info(
            "mail ingest page",
            extra={"received": len(messages), "stored": stored, "orgs": len(links)},
        )
        return IngestResult(received=len(messages), stored=stored)

    async def removed(self, account: SyncAccount, provider_message_ids: Sequence[str]) -> None:
        """Deleted in the mailbox: the source is marked, the organization's copy stays."""
        if not provider_message_ids:
            return
        async with mail_sync_tx(self._db, account.user_id) as conn:
            cur = await conn.execute(
                "select crm_mail_link_orgs(%s) as org_id", (account.mail_account_id,)
            )
            org_ids = [row["org_id"] for row in await cur.fetchall()]
            for org_id in org_ids:
                await _org_tx_context(conn, org_id, account.user_id, account.history_source)
                await repo.mark_removed(
                    conn, org_id, account.mail_account_id, list(provider_message_ids)
                )
