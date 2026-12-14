"""Reading RFC 5322 header fields into the provider-neutral message (#126, #125). Shared by
the providers that only see headers: IMAP (crm.mail.imap.messages) and Gmail metadata
(crm.mail.google.messages). A malformed header is left out, never fatal.

- `conversation_root(...)`: the thread's root Message-ID, the first References id, else
  In-Reply-To, else the message's own. A reply to a CRM-prepared email therefore shares
  the sent message's Message-ID as its conversation, whichever member's mailbox (and
  whichever provider) saw it; that is how reply detection (#82) finds the outreach.
"""

import re
from datetime import UTC, datetime
from email.message import EmailMessage
from email.utils import parsedate_to_datetime
from typing import Any

from crm.mail.provider import Address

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


def header(message: EmailMessage, name: str) -> str | None:
    try:
        value = message.get(name)
    except Exception:  # a malformed header is left out, never fatal
        return None
    return None if value is None else str(value)


def addresses(message: EmailMessage, name: str) -> tuple[Address, ...]:
    try:
        field = message.get(name)
        found = getattr(field, "addresses", ()) if field is not None else ()
    except Exception:
        return ()
    out = []
    for item in found:
        address = (item.addr_spec or "").strip().lower()
        if "@" in address:
            out.append(Address(address=address, name=item.display_name or None))
    return tuple(out)


def parse_date(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = parsedate_to_datetime(value)
    except (TypeError, ValueError, IndexError):
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def own_message_id(message: EmailMessage) -> str | None:
    own = next(iter(message_ids(header(message, "Message-ID"))), None)
    return own[:MAX_ID] if own else None


def conversation_root(message: EmailMessage, own: str | None) -> str | None:
    references = message_ids(header(message, "References"))
    in_reply_to = message_ids(header(message, "In-Reply-To"))
    root = (references or in_reply_to or [own])[0]
    return root[:MAX_ID] if root else None


def kept_headers(message: EmailMessage) -> dict[str, str]:
    return {name: value for name in KEPT_HEADERS if (value := header(message, name))}


def subject(message: EmailMessage) -> str:
    return " ".join((header(message, "Subject") or "").split())[:SUBJECT_LIMIT]


def has_attachments(headers: dict[str, str]) -> bool:
    return (headers.get("Content-Type") or "").lower().startswith("multipart/mixed")
