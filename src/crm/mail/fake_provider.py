"""An in-memory MailProvider (#67) for tests and for local development with
`MAIL_PROVIDER_MODE=fake`, so nobody needs a real mailbox to work on the CRM. Seeded with
fictional messages (crm.mail.fixtures). Like every provider it cannot send (R1); a test
helper marks a draft as sent by the person, as if they pressed Send in Outlook.
"""

import secrets
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode

from crm.mail.graph.client import GraphError
from crm.mail.provider import (
    CreatedDraft,
    DraftAttachment,
    DraftInput,
    DraftLink,
    DraftStatus,
    MailboxProfile,
    MailFolder,
    MessagePage,
    ProviderContext,
    ProviderMessage,
    ProviderTokenSet,
)
from crm.mail.scopes import MICROSOFT_MAIL_SCOPES, build_scope_param

PAGE_SIZE = 2
DELTA_PREFIX = "delta:"
# A small fictional folder tree: Inbox with a rule folder below it, and a top-level one.
FAKE_FOLDERS = (
    MailFolder("inbox", "Inkorgen", None, "inbox"),
    MailFolder("fake-folder-kunder", "Kunder", "inbox"),
    MailFolder("fake-folder-sponsorer", "Sponsorer", None),
    MailFolder("sentitems", "Skickat", None, "sentitems"),
    MailFolder("deleteditems", "Borttaget", None, "deleteditems"),
    MailFolder("junkemail", "Skräppost", None, "junkemail"),
)
_EPOCH = datetime.min.replace(tzinfo=UTC)


class UnknownMessage(LookupError):
    pass


def _stamp(message: ProviderMessage) -> datetime:
    return message.received_at or message.sent_at or _EPOCH


class FakeMailProvider:
    id = "microsoft"
    supports_attachments = True

    def __init__(self, messages: list[ProviderMessage] | None = None) -> None:
        from crm.mail.fixtures import seed_messages

        seeded = messages if messages is not None else seed_messages()
        self._messages: dict[str, ProviderMessage] = {m.provider_message_id: m for m in seeded}
        self._sent_drafts: set[str] = set()
        self._deleted_folders: set[str] = set()
        # Attachments per draft (#122), and a switch that makes attaching fail.
        self.attachments: dict[str, list[DraftAttachment]] = {}
        self.fail_attachments = False
        # What Microsoft grants on connect and refresh; the calendar tests (#127) add the
        # calendar scope.
        self.granted_scopes: tuple[str, ...] = MICROSOFT_MAIL_SCOPES
        # Folders the CRM made ("CRM-utskick", #144) by name, and the next calls' failures
        # (tests: per create_draft call, an exception to raise or None to succeed).
        self.folders: dict[str, str] = {}
        self.create_failures: list[Exception | None] = []
        self.create_calls = 0

    # --- connect -------------------------------------------------------------------

    def build_authorization_url(
        self,
        state: str,
        code_challenge: str,
        redirect_uri: str,
        login_hint: str | None = None,
        scopes: tuple[str, ...] | None = None,
    ) -> str:
        query = {
            "state": state,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
            "redirect_uri": redirect_uri,
            "scope": build_scope_param(scopes or MICROSOFT_MAIL_SCOPES),
        }
        if login_hint:
            query["login_hint"] = login_hint
        return f"https://login.fake.test/authorize?{urlencode(query)}"

    async def exchange_code(
        self, code: str, code_verifier: str, redirect_uri: str
    ) -> tuple[ProviderTokenSet, MailboxProfile]:
        profile = MailboxProfile(
            provider_account_id=f"fake-oid-{code}",
            email_address=f"{code.lower()}@example.com",
            display_name="Fiktiv Brevlåda",
            provider_tenant_id="fake-tenant",
        )
        return self._tokens(), profile

    async def refresh(self, refresh_token: str) -> ProviderTokenSet:
        return self._tokens()

    def _tokens(self) -> ProviderTokenSet:
        return ProviderTokenSet(
            access_token=f"fake-access-{secrets.token_hex(8)}",
            refresh_token=f"fake-refresh-{secrets.token_hex(8)}",
            expires_at=datetime.now(UTC) + timedelta(hours=1),
            granted_scopes=self.granted_scopes,
        )

    # --- sync ----------------------------------------------------------------------

    async def list_messages(
        self,
        ctx: ProviderContext,
        folder_id: str,
        cursor: str | None,
        since: datetime | None,
    ) -> MessagePage:
        if folder_id in self._deleted_folders:
            raise GraphError(404, "ErrorItemNotFound")
        in_folder = [m for m in self._messages.values() if m.folder_id == folder_id]
        if cursor and cursor.startswith(DELTA_PREFIX):
            # Changes since the delta cursor: messages added after it (insertion order).
            seen = int(cursor.removeprefix(DELTA_PREFIX))
            return MessagePage(
                messages=tuple(in_folder[seen:]),
                delta_cursor=f"{DELTA_PREFIX}{len(in_folder)}",
            )
        page = self._page(folder_id, cursor, since)
        if page.has_more:
            return page
        return replace(page, delta_cursor=f"{DELTA_PREFIX}{len(in_folder)}")

    def _page(self, folder_id: str, cursor: str | None, since: datetime | None) -> MessagePage:
        matching = sorted(
            (
                m
                for m in self._messages.values()
                if m.folder_id == folder_id and (since is None or _stamp(m) >= since)
            ),
            key=lambda m: (_stamp(m), m.provider_message_id),
        )
        start = int(cursor) if cursor else 0
        page = matching[start : start + PAGE_SIZE]
        more = start + PAGE_SIZE < len(matching)
        return MessagePage(
            messages=tuple(page),
            next_cursor=str(start + PAGE_SIZE) if more else None,
            has_more=more,
        )

    async def list_history(
        self,
        ctx: ProviderContext,
        folder_id: str,
        cursor: str | None,
        since: datetime | None,
    ) -> MessagePage:
        return self._page(folder_id, cursor, since)

    async def search_messages(
        self, ctx: ProviderContext, address: str, cursor: str | None
    ) -> MessagePage:
        wanted = address.lower()

        def involves(m: ProviderMessage) -> bool:
            people = [m.from_, *m.to, *m.cc, *m.bcc]
            return any(p is not None and p.address.lower() == wanted for p in people)

        found = sorted(
            (m for m in self._messages.values() if involves(m)),
            key=lambda m: (_stamp(m), m.provider_message_id),
            reverse=True,
        )
        start = int(cursor) if cursor else 0
        page = found[start : start + PAGE_SIZE]
        more = start + PAGE_SIZE < len(found)
        return MessagePage(
            messages=tuple(page),
            next_cursor=str(start + PAGE_SIZE) if more else None,
            has_more=more,
        )

    async def list_folders(self, ctx: ProviderContext) -> list[MailFolder]:
        return [f for f in FAKE_FOLDERS if f.id not in self._deleted_folders]

    def delete_folder(self, folder_id: str) -> None:
        """Tests: the folder is deleted in Outlook; its delta answers 404."""
        self._deleted_folders.add(folder_id)

    def add_message(self, message: ProviderMessage) -> None:
        """Tests and local development: a message arrives in the mailbox."""
        self._messages[message.provider_message_id] = message

    async def get_message(
        self,
        ctx: ProviderContext,
        provider_message_id: str,
        include_body: bool = False,
        include_headers: bool = False,
    ) -> ProviderMessage:
        message = self._messages.get(provider_message_id)
        if message is None:
            raise UnknownMessage(provider_message_id)
        return replace(
            message,
            body_text=message.body_text if include_body else None,
            headers=message.headers if include_headers else None,
            message_class=message.message_class if include_headers else None,
        )

    # --- drafts --------------------------------------------------------------------

    async def ensure_folder(self, ctx: ProviderContext, display_name: str) -> str:
        if display_name not in self.folders:
            self.folders[display_name] = f"fake-folder-{secrets.token_hex(4)}"
        return self.folders[display_name]

    def delete_made_folder(self, display_name: str) -> None:
        """Tests: the member deleted the folder in Outlook."""
        self.folders.pop(display_name, None)

    async def create_draft(self, ctx: ProviderContext, draft: DraftInput) -> CreatedDraft:
        self.create_calls += 1
        failure = self.create_failures.pop(0) if self.create_failures else None
        if failure is not None:
            raise failure
        if draft.folder_id is not None and draft.folder_id not in self.folders.values():
            raise GraphError(404, "ErrorItemNotFound")
        message_id = f"fake-draft-{secrets.token_hex(6)}"
        link = f"https://outlook.fake.test/drafts/{message_id}"
        self._messages[message_id] = ProviderMessage(
            provider_message_id=message_id,
            internet_message_id=None,
            conversation_id=None,
            is_draft=True,
            folder_id=draft.folder_id or "drafts",
            subject=draft.subject,
            body_preview=draft.body_text[:255],
            body_text=draft.body_text,
            from_=None,
            to=draft.to,
            cc=draft.cc,
            web_link=link,
            headers={"X-CRM-Draft": draft.correlation_id} if draft.correlation_id else None,
        )
        return CreatedDraft(
            provider_message_id=message_id, web_link=link, created_at=datetime.now(UTC)
        )

    async def create_reply_draft(
        self, ctx: ProviderContext, message_id: str, draft: DraftInput
    ) -> CreatedDraft:
        """Like Graph's createReply (#92): a draft in the original's thread, addressed to
        `draft.to`, the subject prefixed as Outlook would."""
        original = self._messages.get(message_id)
        if original is None:
            raise GraphError(404, "ErrorItemNotFound")
        subject = f"SV: {original.subject}".strip()
        created = await self.create_draft(ctx, replace(draft, subject=subject))
        message = self._messages[created.provider_message_id]
        self._messages[created.provider_message_id] = replace(
            message, conversation_id=original.conversation_id
        )
        return replace(created, conversation_id=original.conversation_id, subject=subject)

    async def find_draft(
        self, ctx: ProviderContext, correlation_id: str, folder_id: str | None = None
    ) -> CreatedDraft | None:
        for message in self._messages.values():
            if (
                message.is_draft
                and message.folder_id == (folder_id or "drafts")
                and (message.headers or {}).get("X-CRM-Draft") == correlation_id
            ):
                return CreatedDraft(
                    provider_message_id=message.provider_message_id,
                    web_link=message.web_link,
                    has_attachments=bool(self.attachments.get(message.provider_message_id)),
                )
        return None

    async def add_attachments(
        self, ctx: ProviderContext, draft: CreatedDraft, attachments: list[DraftAttachment]
    ) -> None:
        if self.fail_attachments:
            raise GraphError(500, "ErrorInternalServerError")
        if draft.provider_message_id not in self._messages:
            raise GraphError(404, "ErrorItemNotFound")
        self.attachments.setdefault(draft.provider_message_id, []).extend(attachments)

    async def delete_draft(self, ctx: ProviderContext, draft: CreatedDraft) -> None:
        self._messages.pop(draft.provider_message_id, None)
        self.attachments.pop(draft.provider_message_id, None)

    def drafts(self) -> list[ProviderMessage]:
        """Test helper: the drafts in the mailbox."""
        return [m for m in self._messages.values() if m.is_draft]

    async def get_draft_status(self, ctx: ProviderContext, draft: CreatedDraft) -> DraftStatus:
        if draft.provider_message_id in self._sent_drafts:
            return "sent"
        return "draft" if draft.provider_message_id in self._messages else "not_found"

    async def get_draft_link(self, ctx: ProviderContext, draft: CreatedDraft) -> DraftLink:
        url = draft.web_link or f"https://outlook.fake.test/drafts/{draft.provider_message_id}"
        return DraftLink(url=url, opens_in_edit_mode=True)

    # --- test helpers ----------------------------------------------------------------

    def mark_draft_as_sent_by_user(self, provider_message_id: str) -> None:
        """What happens when the person presses Send in Outlook (never the CRM)."""
        message = self._messages.pop(provider_message_id)
        self._sent_drafts.add(provider_message_id)
        sent_id = f"{provider_message_id}-sent"
        self._messages[sent_id] = replace(
            message,
            provider_message_id=sent_id,
            is_draft=False,
            folder_id="sentitems",
            sent_at=datetime.now(UTC),
        )
