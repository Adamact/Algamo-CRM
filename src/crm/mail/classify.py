"""What kind of inbound email this is (#82): an automatic reply, a bounce, or a message a
person wrote. Pure: it reads the headers the sync kept (RFC 3834 and the usual vendor
headers), the sender and the subject, and nothing else.

Outlook's message class is checked first (#89): it is set even when the headers are
missing. Out-of-office replies and bounces must never count as an answer from the contact: the
follow-up queue should only stop chasing people who actually replied.
"""

import re
from typing import Literal

from crm.mail.provider import ProviderMessage

Kind = Literal["auto_reply", "bounce", "normal"]

AUTO_REPLY_SUBJECTS = (
    "automatiskt svar",
    "autosvar",
    "frånvaro",
    "frånvarande",
    "automatic reply",
    "out of office",
    "abwesenheitsnotiz",
)
BOUNCE_SUBJECTS = (
    "undeliverable",
    "det gick inte att leverera",
    "olevererbart",
    "delivery status notification",
    "mail delivery failed",
)
AUTO_PRECEDENCE = frozenset({"auto_reply", "auto-reply", "bulk", "junk"})
_BOUNCE_SENDER = re.compile(r"^(mailer-daemon|postmaster|microsoftexchange[0-9a-f]*)@", re.I)
# "SV:", "RE:" and friends in front of the actual subject.
_PREFIX = re.compile(r"^\s*((sv|re|vb|fw|fwd|vs|aw)\s*:\s*)+", re.I)


# Outlook message classes (PidTagMessageClass), compared case-insensitively by prefix.
OOF_MESSAGE_CLASS = "ipm.note.rules.ooftemplate.microsoft"
NDR_MESSAGE_CLASS = "report.ipm.note.ndr"


def _message_class(message: ProviderMessage) -> str:
    return (message.message_class or "").strip().casefold()


def _headers(message: ProviderMessage) -> dict[str, str]:
    return {name.lower(): value for name, value in (message.headers or {}).items()}


def _subject(message: ProviderMessage) -> str:
    return " ".join(_PREFIX.sub("", message.subject or "").split()).casefold()


def has_auto_reply_subject(message: ProviderMessage) -> bool:
    return _subject(message).startswith(AUTO_REPLY_SUBJECTS)


def is_bounce(message: ProviderMessage) -> bool:
    if _message_class(message).startswith(NDR_MESSAGE_CLASS):
        return True
    headers = _headers(message)
    sender = message.from_.address if message.from_ else ""
    if _BOUNCE_SENDER.match(sender.strip()):
        return True
    if headers.get("content-type", "").strip().lower().startswith("multipart/report"):
        return True
    subject = (message.subject or "").casefold()
    return any(marker in subject for marker in BOUNCE_SUBJECTS)


def is_auto_reply(message: ProviderMessage) -> bool:
    if _message_class(message).startswith(OOF_MESSAGE_CLASS):
        return True
    headers = _headers(message)
    submitted = headers.get("auto-submitted")
    if submitted is not None and submitted.strip().lower().split(";")[0] != "no":
        return True
    if "x-autoreply" in headers or "x-autorespond" in headers:
        return True
    if headers.get("precedence", "").strip().lower() in AUTO_PRECEDENCE:
        return True
    # Exchange sets X-Auto-Response-Suppress on ordinary mail too: only with the subject.
    return has_auto_reply_subject(message)


def classify(message: ProviderMessage) -> Kind:
    """A bounce wins over an auto-reply: delivery reports are auto-submitted too."""
    if is_bounce(message):
        return "bounce"
    if is_auto_reply(message):
        return "auto_reply"
    return "normal"
