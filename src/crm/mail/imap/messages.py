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
import re
from datetime import UTC, datetime
from email import policy
from email.message import EmailMessage
from email.parser import BytesHeaderParser
from email.utils import parsedate_to_datetime
from typing import Any

from crm.mail.imap.client import FetchedHeaders
from crm.mail.provider import Address, ProviderMessage

logger = logging.getLogger("crm.mail.imap")

_MESSAGE_ID = re.compile(r"<[^<>\s]+>")
# Kept for classification (#82) and send detection (#81); never a body.
KEPT_HEADERS = (
    "Auto-Submitted",
    "Precedence",
    "X-Autoreply",
    "X-Autorespond",
    "Content-Type",
    "X-Algamo-CRM-Draft-Id",
    "In-Reply-To",
    "References",
)
MAX_ID = 990
SUBJECT_LIMIT = 998


def message_ids(value: Any) -> list[str]:
    return _MESSAGE_ID.findall(str(value or ""))


def _header(message: EmailMessage, name: str) -> str | None:
    try:
        value = message.get(name)
    except Exception:  # a malformed header is left out, never fatal
        return None
    return None if value is None else str(value)


def _addresses(message: EmailMessage, name: str) -> tuple[Address, ...]:
    try:
        header = message.get(name)
        found = getattr(header, "addresses", ()) if header is not None else ()
    except Exception:
        return ()
    out = []
    for item in found:
        address = (item.addr_spec or "").strip().lower()
        if "@" in address:
            out.append(Address(address=address, name=item.display_name or None))
    return tuple(out)


def _date(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = parsedate_to_datetime(value)
    except (TypeError, ValueError, IndexError):
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def to_provider_message(
    folder: str, uid_validity: int | None, fetched: FetchedHeaders
) -> ProviderMessage:
    parsed = BytesHeaderParser(policy=policy.default).parsebytes(fetched.header)
    assert isinstance(parsed, EmailMessage)  # noqa: S101 - policy.default makes one
    own = next(iter(message_ids(_header(parsed, "Message-ID"))), None)
    own = own[:MAX_ID] if own else None
    references = message_ids(_header(parsed, "References"))
    in_reply_to = message_ids(_header(parsed, "In-Reply-To"))
    root = (references or in_reply_to or [own])[0]
    provider_id = (
        f"imap:{folder}:{own}" if own else f"imap:{folder}:{uid_validity or 0}:{fetched.uid}"
    )
    headers = {name: value for name in KEPT_HEADERS if (value := _header(parsed, name))}
    sent_at = _date(_header(parsed, "Date"))
    senders = _addresses(parsed, "From")
    content_type = (headers.get("Content-Type") or "").lower()
    return ProviderMessage(
        provider_message_id=provider_id[:1000],
        internet_message_id=own,
        conversation_id=root[:MAX_ID] if root else None,
        is_draft="\\draft" in {f.lower() for f in fetched.flags},
        folder_id=folder,
        subject=" ".join((_header(parsed, "Subject") or "").split())[:SUBJECT_LIMIT],
        body_preview="",
        from_=senders[0] if senders else None,
        to=_addresses(parsed, "To"),
        cc=_addresses(parsed, "Cc"),
        sent_at=sent_at,
        received_at=fetched.internal_date or sent_at,
        has_attachments=content_type.startswith("multipart/mixed"),
        body_text=None,
        headers=headers,
    )
