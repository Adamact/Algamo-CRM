"""A Gmail message's metadata to the provider-neutral `ProviderMessage` (#125), so the sync
feeds the same ingest, matching, send detection and reply detection as Microsoft Graph and
IMAP (#77, #81, #82). Headers and labels only: `body_text` is None and `body_preview` is
empty, always. Google's `snippet` (a few words of the body) is dropped unread.

- `provider_message_id` is `gmail:<Gmail message id>`: Gmail's id never changes, so a
  message found again by a resync is the same source row (no duplicates).
- `conversation_id` is the thread's RFC root Message-ID (crm.mail.headers), as for IMAP,
  not Gmail's threadId: the root is the same in every member's mailbox and provider, so a
  reply seen by a colleague's Outlook still finds the outreach of a Gmail send.
- `folder_id` is `sentitems` for a message labelled SENT (also when it is in INBOX too,
  as a message to oneself is), else `inbox` for INBOX. Drafts, spam, trash and chats, and
  messages with neither label, are not synced (`None`).
- `received_at` is Gmail's `internalDate`. `sent_at` of a sent message is `internalDate`
  too (when Gmail accepted it, to the millisecond: what send detection compares with the
  draft's time); of a received one the Date header, else `internalDate`.
"""

from datetime import UTC, datetime
from email import policy
from email.message import EmailMessage
from email.parser import HeaderParser
from typing import Any

from crm.mail import headers as h
from crm.mail.google.client import SKIPPED_LABELS
from crm.mail.provider import ProviderMessage

PREFIX = "gmail:"
# Gmail header values are single lines; a line break is never passed into the parser.
_VALUE_LIMIT = 8000


def provider_id(gmail_id: str) -> str:
    return f"{PREFIX}{gmail_id}"


def folder_of(labels: Any) -> str | None:
    found = {str(label) for label in labels or ()}
    if found & SKIPPED_LABELS:
        return None
    if "SENT" in found:
        return "sentitems"
    if "INBOX" in found:
        return "inbox"
    return None


def internal_date(raw: dict[str, Any]) -> datetime | None:
    try:
        millis = int(str(raw.get("internalDate")))
    except (TypeError, ValueError):
        return None
    return datetime.fromtimestamp(millis / 1000, tz=UTC)


def _parsed_headers(raw: dict[str, Any]) -> EmailMessage:
    payload = raw.get("payload") if isinstance(raw.get("payload"), dict) else {}
    lines = []
    for item in payload.get("headers") or []:
        if not isinstance(item, dict):
            continue
        name, value = item.get("name"), item.get("value")
        if not isinstance(name, str) or not isinstance(value, str):
            continue
        if not name or any(c in name for c in ":\r\n") or not name.isascii():
            continue
        clean = " ".join(value.replace("\r", " ").replace("\n", " ").split())[:_VALUE_LIMIT]
        lines.append(f"{name}: {clean}")
    parsed = HeaderParser(policy=policy.default).parsestr("\n".join(lines) + "\n\n")
    assert isinstance(parsed, EmailMessage)  # noqa: S101 - policy.default makes one
    return parsed


def to_provider_message(raw: dict[str, Any]) -> ProviderMessage | None:
    """None for a message the sync leaves alone (a draft, spam, trash, a chat, or neither
    SENT nor INBOX)."""
    gmail_id = raw.get("id")
    folder = folder_of(raw.get("labelIds"))
    if not isinstance(gmail_id, str) or not gmail_id or folder is None:
        return None
    parsed = _parsed_headers(raw)
    own = h.own_message_id(parsed)
    kept = h.kept_headers(parsed)
    received = internal_date(raw)
    dated = h.parse_date(h.header(parsed, "Date"))
    sent_at = (received or dated) if folder == "sentitems" else (dated or received)
    senders = h.addresses(parsed, "From")
    return ProviderMessage(
        provider_message_id=provider_id(gmail_id)[:1000],
        internet_message_id=own,
        conversation_id=h.conversation_root(parsed, own),
        is_draft=False,
        folder_id=folder,
        subject=h.subject(parsed),
        body_preview="",
        from_=senders[0] if senders else None,
        to=h.addresses(parsed, "To"),
        cc=h.addresses(parsed, "Cc"),
        sent_at=sent_at,
        received_at=received or sent_at,
        has_attachments=h.has_attachments(kept),
        body_text=None,
        headers=kept,
    )
