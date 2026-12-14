"""`ImapProvider` (#126): drafts in the Drafts folder of any IMAP mailbox, for members whose
email is neither Microsoft nor Google (a Swedish web host such as one.com, Loopia or
Binero). The CRM appends the draft; the member opens it in their own mail program and
presses Send (R1). SMTP is never configured, stored or used, and this class has nothing
that sends: tests/unit/test_mail_provider.py checks every attribute name.

    provider = ImapProvider(settings)
    created = await provider.create_draft(mailbox, DraftInput(...), attachments)

The draft is an RFC 5322 message built with the standard library (crm.mail.mime): UTF-8,
encoded headers for å/ä/ö in names and the subject, a generated Message-ID (stored on the
draft row: what send detection matches the sent copy on) and `X-Algamo-CRM-Draft-Id`.
It is appended with the flags `\\Draft \\Seen`. There is no link to open it: the result
kind is `server_draft_no_link` and the UI says "Utkastet ligger i mappen Utkast i ditt
e-postprogram - öppna det där och tryck Skicka".

Unlike the OAuth providers it is not in the mail registry: it has no authorization flow,
and each call needs the mailbox's own login (`ImapMailbox`). Each call is one IMAP session
of at most `client.SESSION_SECONDS`; the caller holds the mailbox's lock around it
(crm.mail.imap.lock), so it never runs beside the poll.
"""

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass

from crm.core import clock
from crm.core.config import Settings
from crm.mail.imap import client, utf7
from crm.mail.imap.client import Folder, ImapAccount, ImapError
from crm.mail.imap.messages import to_provider_message
from crm.mail.mime import DRAFT_ID_HEADER, build_draft_message, new_message_id
from crm.mail.provider import Address, CreatedDraft, DraftAttachment, DraftInput

RESULT_KIND = "server_draft_no_link"


@dataclass(frozen=True)
class ImapMailbox:
    """One member's IMAP mailbox: the login and where drafts go."""

    login: ImapAccount
    email_address: str
    display_name: str | None
    drafts_folder: str


class ImapProvider:
    id = "imap"
    supports_server_drafts = True
    supports_attachments = True
    supports_reply_detection = True

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    async def _addresses(self, login: ImapAccount) -> tuple[str, ...]:
        return await client.resolve(login.host, login.port, self._settings)

    async def list_folders(self, login: ImapAccount) -> list[Folder]:
        """The connection test of "Anslut via IMAP": TLS, LOGIN, LIST."""
        addresses = await self._addresses(login)

        def work() -> list[Folder]:
            with client.open_session(login, addresses, self._settings) as session:
                return session.list_folders()

        return await asyncio.to_thread(work)

    async def create_draft(
        self,
        mailbox: ImapMailbox,
        draft: DraftInput,
        attachments: Sequence[DraftAttachment] = (),
    ) -> CreatedDraft:
        """APPEND the draft to the Drafts folder. Raises ImapError."""
        addresses = await self._addresses(mailbox.login)
        message_id = new_message_id(mailbox.email_address)
        created_at = clock.now()
        message = build_draft_message(
            from_=Address(mailbox.email_address, mailbox.display_name),
            to=draft.to,
            cc=draft.cc,
            subject=draft.subject,
            body_text=draft.body_text,
            body_html=draft.body_html,
            draft_id=draft.correlation_id,
            message_id=message_id,
            date=created_at,
            attachments=attachments,
        )
        raw_folder = utf7.encode(mailbox.drafts_folder)

        def work() -> tuple[int, int] | None:
            with client.open_session(mailbox.login, addresses, self._settings) as session:
                return session.append_draft(raw_folder, message.as_bytes())

        appended = await asyncio.to_thread(work)
        provider_id = (
            f"imap:drafts:{appended[0]}:{appended[1]}" if appended else f"imap:drafts:{message_id}"
        )
        return CreatedDraft(
            provider_message_id=provider_id,
            web_link=None,
            created_at=created_at,
            internet_message_id=message_id,
            conversation_id=message_id,
            has_attachments=bool(attachments),
        )

    async def find_draft(self, mailbox: ImapMailbox, correlation_id: str) -> CreatedDraft | None:
        """The draft with this correlation id, if it is already in the Drafts folder: a
        retry after a timeout looks here before appending a second one."""
        addresses = await self._addresses(mailbox.login)
        raw_folder = utf7.encode(mailbox.drafts_folder)

        def work() -> CreatedDraft | None:
            with client.open_session(mailbox.login, addresses, self._settings) as session:
                status = session.examine(raw_folder)
                uids = session.find_by_header(DRAFT_ID_HEADER, correlation_id)
                if not uids:
                    return None
                fetched = session.fetch_headers(uids[-1:])
            if not fetched:
                return None
            found = to_provider_message("drafts", status.uid_validity, fetched[0])
            return CreatedDraft(
                provider_message_id=f"imap:drafts:{status.uid_validity}:{fetched[0].uid}",
                internet_message_id=found.internet_message_id,
                conversation_id=found.internet_message_id,
                has_attachments=found.has_attachments,
            )

        return await asyncio.to_thread(work)


__all__ = ["RESULT_KIND", "ImapError", "ImapMailbox", "ImapProvider"]
