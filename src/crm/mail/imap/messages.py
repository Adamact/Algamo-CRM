"""IMAP header fields to the provider-neutral `ProviderMessage` (#126), so the poll feeds
the same ingest, matching, send detection and reply detection as Microsoft Graph (#77,
#81, #82). Headers only: `body_text` is None and `body_preview` is empty, always.

- `provider_message_id` is `imap:<folder>:<Message-ID>`: the same message read again after
  a UIDVALIDITY change, or found by a rescan, is the same source row (no duplicates).
  Without a Message-ID it is `imap:<folder>:<UIDVALIDITY>:<UID>`.
- `conversation_id` is the thread's root: the first References id, else In-Reply-To, else
  the message's own Message-ID. A reply to a CRM draft therefore shares the draft's
  Message-ID as its conversation, which is how reply detection finds the outreach.
- `folder_id` is `inbox` or `sentitems`, the names the ingest uses for direction.
"""

import logging
from email import policy
from email.message import EmailMessage
from email.parser import BytesHeaderParser

from crm.mail import headers as h
from crm.mail.imap.client import FetchedHeaders
from crm.mail.provider import ProviderMessage

logger = logging.getLogger("crm.mail.imap")

# Kept for existing imports; the parsing is shared with Gmail (#125): crm.mail.headers.
KEPT_HEADERS = h.KEPT_HEADERS
message_ids = h.message_ids


def to_provider_message(
    folder: str, uid_validity: int | None, fetched: FetchedHeaders
) -> ProviderMessage:
    parsed = BytesHeaderParser(policy=policy.default).parsebytes(fetched.header)
    assert isinstance(parsed, EmailMessage)  # noqa: S101 - policy.default makes one
    own = h.own_message_id(parsed)
    provider_id = (
        f"imap:{folder}:{own}" if own else f"imap:{folder}:{uid_validity or 0}:{fetched.uid}"
    )
    kept = h.kept_headers(parsed)
    sent_at = h.parse_date(h.header(parsed, "Date"))
    senders = h.addresses(parsed, "From")
    return ProviderMessage(
        provider_message_id=provider_id[:1000],
        internet_message_id=own,
        conversation_id=h.conversation_root(parsed, own),
        is_draft="\\draft" in {f.lower() for f in fetched.flags},
        folder_id=folder,
        subject=h.subject(parsed),
        body_preview="",
        from_=senders[0] if senders else None,
        to=h.addresses(parsed, "To"),
        cc=h.addresses(parsed, "Cc"),
        sent_at=sent_at,
        received_at=fetched.internal_date or sent_at,
        has_attachments=h.has_attachments(kept),
        body_text=None,
        headers=kept,
    )
