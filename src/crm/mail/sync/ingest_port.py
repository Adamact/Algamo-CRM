"""The seam between the sync engine (#76) and message storage (#77).

    ingestor.ingest(account, links, messages, fetch_full) -> IngestResult

The engine fetches each mailbox once per run and hands the messages, with **every active
organization link** of that mailbox, to the ingestor, which decides per organization what
to store. `fetch_full(id)` returns the message with its body and headers, fetched at most
once per run even when several organizations store it. Ingestion is idempotent on
`(mail_account_id, provider_message_id)`: a resumed or repeated page changes nothing.

Until #77 lands, `CountingIngestor` only counts (and lets tests see what it was given).
"""

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from typing import Protocol
from uuid import UUID

from crm.mail.provider import ProviderMessage
from crm.tenant.tx import Source

FetchFull = Callable[[str], Awaitable[ProviderMessage]]


@dataclass(frozen=True)
class SyncAccount:
    mail_account_id: UUID
    user_id: UUID
    # Which provider fed the messages: "imap" (#126) records its outreach with source
    # `imap` and its history as "IMAP-synk"; "google" (#125, Gmail metadata) as `gmail`
    # and "Gmail-synk"; Graph as `graph` and "E-postsynk".
    provider: str = "microsoft"

    @property
    def history_source(self) -> Source:
        if self.provider == "imap":
            return "imap_sync"
        if self.provider == "google":
            return "gmail_sync"
        return "email-sync"


@dataclass(frozen=True)
class SyncLink:
    link_id: UUID
    organization_id: UUID
    backfill_status: str
    backfill_days: int


@dataclass(frozen=True)
class IngestResult:
    received: int = 0
    stored: int = 0


class MessageIngestor(Protocol):
    async def ingest(
        self,
        account: SyncAccount,
        links: Sequence[SyncLink],
        messages: Sequence[ProviderMessage],
        fetch_full: FetchFull,
    ) -> IngestResult: ...

    async def removed(self, account: SyncAccount, provider_message_ids: Sequence[str]) -> None:
        """Messages deleted in the mailbox: the CRM copy stays (R4); #77 marks the source."""
        ...


@dataclass
class CountingIngestor:
    """Stores nothing. Remembers which message ids each organization was offered."""

    offered: dict[UUID, set[str]] = field(default_factory=dict)
    calls: int = 0
    removed_ids: set[str] = field(default_factory=set)

    async def ingest(
        self,
        account: SyncAccount,
        links: Sequence[SyncLink],
        messages: Sequence[ProviderMessage],
        fetch_full: FetchFull,
    ) -> IngestResult:
        self.calls += 1
        for link in links:
            seen = self.offered.setdefault(link.organization_id, set())
            seen.update(m.provider_message_id for m in messages)
        return IngestResult(received=len(messages), stored=0)

    async def removed(self, account: SyncAccount, provider_message_ids: Sequence[str]) -> None:
        self.removed_ids.update(provider_message_ids)


_ingestor: MessageIngestor | None = None


def set_ingestor(ingestor: MessageIngestor | None) -> None:
    """#77 installs the real ingestor at import time; tests install their own."""
    global _ingestor
    _ingestor = ingestor


def get_ingestor() -> MessageIngestor:
    global _ingestor
    if _ingestor is None:
        _ingestor = CountingIngestor()
    return _ingestor
