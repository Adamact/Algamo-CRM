"""Seams other mail issues plug into, so they never edit the ingestor (#77):

- `register_exclusion(check)`: #78's exclusions. `is_excluded(org_id, user_id, addresses)`
  is False until a check is registered.
- `register_post_ingest(hook)`: #81 (send detection) and #82 (reply detection) run after
  an organization stored a message, in the same transaction.
"""

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from uuid import UUID

from crm.mail.ingest.matcher import Participant
from crm.mail.provider import ProviderMessage
from crm.tenant.tx import Connection

ExclusionCheck = Callable[[Connection, UUID, UUID, Sequence[str]], Awaitable[bool]]


@dataclass(frozen=True)
class StoredMessage:
    organization_id: UUID
    email_message_id: UUID
    mail_account_id: UUID
    user_id: UUID
    # False when the organization already had the message (another member's mailbox).
    created: bool
    direction: str
    # With body and headers (fetched once for every organization that stores it).
    message: ProviderMessage
    participants: tuple[Participant, ...]
    # The mailbox's provider (#126): IMAP outreach is recorded with source `imap`, Gmail
    # metadata sync (#125) with source `gmail`.
    provider: str = "microsoft"

    @property
    def outreach_source(self) -> str:
        """`outreach_events.source`: what noticed it in the mailbox."""
        return {"imap": "imap", "google": "gmail"}.get(self.provider, "graph")


PostIngestHook = Callable[[Connection, StoredMessage], Awaitable[None]]

_exclusions: list[ExclusionCheck] = []
_post_ingest: list[PostIngestHook] = []


def register_exclusion(check: ExclusionCheck) -> ExclusionCheck:
    _exclusions.append(check)
    return check


def register_post_ingest(hook: PostIngestHook) -> PostIngestHook:
    _post_ingest.append(hook)
    return hook


def unregister(hook: object) -> None:
    """For tests."""
    if hook in _exclusions:
        _exclusions.remove(hook)  # type: ignore[arg-type]
    if hook in _post_ingest:
        _post_ingest.remove(hook)  # type: ignore[arg-type]


async def is_excluded(
    conn: Connection, organization_id: UUID, user_id: UUID, addresses: Sequence[str]
) -> bool:
    for check in list(_exclusions):
        if await check(conn, organization_id, user_id, addresses):
            return True
    return False


async def run_post_ingest(conn: Connection, stored: StoredMessage) -> None:
    for hook in list(_post_ingest):
        await hook(conn, stored)
