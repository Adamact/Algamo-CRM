"""RFC 5322 messages built with the standard library (#74): the downloadable .eml of a
prepared email. No mail-sending library and no network: the file is opened by the
person's own mail client, where they press Send (R1).

    message = build_mime_message(to=..., cc=..., subject=..., body_text=..., body_html=...,
                                 draft_id=...)
    message.as_bytes()

- `X-Unsent: 1` makes Outlook open the file as an editable draft.
- No `From` and no `Date`: the mail client fills them in when the person sends.
- `multipart/alternative` with a UTF-8 plain-text and HTML part, quoted-printable;
  display names and the subject are RFC 2047-encoded by the policy.

`build_draft_message` is the IMAP draft (#126): the same parts plus From, Date, a
generated Message-ID and the attachments, appended to the member's Drafts folder.
"""

import contextlib
import re
from collections.abc import Sequence
from datetime import datetime
from email import policy
from email.headerregistry import Address as HeaderAddress
from email.message import EmailMessage
from email.utils import format_datetime, make_msgid

from crm.mail.provider import Address, DraftAttachment

DRAFT_ID_HEADER = "X-Algamo-CRM-Draft-Id"
# CRLF line endings, as mail files have; headers ASCII-only (RFC 2047 for the rest).
EML_POLICY = policy.default.clone(linesep="\r\n")
_SLUG_MAP = str.maketrans({"å": "a", "ä": "a", "ö": "o", "é": "e", "ü": "u"})
_NOT_SLUG = re.compile(r"[^a-z0-9]+")
MAX_SLUG = 60


def _header_address(address: Address) -> HeaderAddress:
    local, _, domain = address.address.rpartition("@")
    with contextlib.suppress(UnicodeError):
        domain = domain.encode("idna").decode("ascii")
    return HeaderAddress(display_name=address.name or "", username=local, domain=domain)


def build_mime_message(
    *,
    to: Sequence[Address],
    cc: Sequence[Address] = (),
    subject: str,
    body_text: str,
    body_html: str,
    draft_id: str,
) -> EmailMessage:
    message = EmailMessage(policy=EML_POLICY)
    message["X-Unsent"] = "1"
    message["To"] = [_header_address(a) for a in to]
    if cc:
        message["Cc"] = [_header_address(a) for a in cc]
    message["Subject"] = " ".join(subject.split())
    message[DRAFT_ID_HEADER] = draft_id
    message.set_content(body_text, subtype="plain", charset="utf-8", cte="quoted-printable")
    message.add_alternative(body_html, subtype="html", charset="utf-8", cte="quoted-printable")
    # Only the message itself carries MIME-Version, not its parts.
    for part in message.iter_parts():
        del part["MIME-Version"]
    # A stable boundary: the same draft always gives the same file.
    message.set_boundary(f"=_algamo_crm_{draft_id.replace('-', '')}")
    return message


def build_draft_message(
    *,
    from_: Address,
    to: Sequence[Address],
    cc: Sequence[Address] = (),
    subject: str,
    body_text: str,
    body_html: str,
    draft_id: str,
    message_id: str,
    date: datetime,
    attachments: Sequence[DraftAttachment] = (),
) -> EmailMessage:
    """The draft the CRM appends to an IMAP Drafts folder (#126): a whole RFC 5322 message
    with From, Date and a generated Message-ID (stored on the draft row, what send
    detection matches the sent copy on), the correlation header, a UTF-8 plain-text and
    HTML alternative and the attachments (#122). The member's own mail program sends it."""
    message = EmailMessage(policy=EML_POLICY)
    message["From"] = _header_address(from_)
    message["To"] = [_header_address(a) for a in to]
    if cc:
        message["Cc"] = [_header_address(a) for a in cc]
    message["Subject"] = " ".join(subject.split())
    message["Date"] = format_datetime(date)
    message["Message-ID"] = message_id
    message[DRAFT_ID_HEADER] = draft_id
    message.set_content(body_text, subtype="plain", charset="utf-8", cte="quoted-printable")
    message.add_alternative(body_html, subtype="html", charset="utf-8", cte="quoted-printable")
    for attachment in attachments:
        maintype, _, subtype = attachment.content_type.partition("/")
        message.add_attachment(
            attachment.content,
            maintype=maintype or "application",
            subtype=subtype or "octet-stream",
            filename=attachment.name,
        )
    return message


def new_message_id(address: str) -> str:
    """`<random@domain>` with the sender's domain, as mail programs make them."""
    domain = address.rpartition("@")[2] or "localhost"
    with contextlib.suppress(UnicodeError):
        domain = domain.encode("idna").decode("ascii")
    return make_msgid(idstring="algamo-crm", domain=domain)


def eml_filename(subject: str) -> str:
    """`utkast-{slug}.eml`, ASCII only (å and ä become a, ö becomes o)."""
    slug = _NOT_SLUG.sub("-", subject.lower().translate(_SLUG_MAP)).strip("-")[:MAX_SLUG]
    slug = slug.strip("-")
    return f"utkast-{slug}.eml" if slug else "utkast.eml"
