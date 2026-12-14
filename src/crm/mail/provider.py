"""The provider-neutral mail interface (#67). Compose, sync, reply detection and the
timeline talk to a `MailProvider`, never to Microsoft Graph (or later Gmail, IMAP)
directly. Outlook ships first (#69, #74, #76); `FakeMailProvider` serves tests and local
development (`MAIL_PROVIDER_MODE=fake`).

**The interface has no send method** (R1, docs/email/never-send.md): the CRM creates
drafts that a person sends from their own mail client. tests/unit/test_mail_provider.py
fails if any attribute of the protocol or of a registered implementation names sending.
"""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, Protocol, runtime_checkable

# "imap" (#126) has no OAuth: crm.mail.providers.imap, with a password instead of tokens.
ProviderId = Literal["microsoft", "google", "imap"]
DraftStatus = Literal["draft", "sent", "not_found"]
# Well-known folders every provider maps: the inbox and the sent mail.
WELL_KNOWN_FOLDERS = ("inbox", "sentitems")


@dataclass(frozen=True)
class ProviderTokenSet:
    access_token: str
    refresh_token: str
    expires_at: datetime
    granted_scopes: tuple[str, ...]

    def __repr__(self) -> str:  # tokens never reach logs or error reports
        return f"ProviderTokenSet(expires_at={self.expires_at!r}, scopes={self.granted_scopes!r})"


@dataclass(frozen=True)
class MailboxProfile:
    # Entra object id (oid), later Google sub.
    provider_account_id: str
    email_address: str
    display_name: str | None = None
    # Entra tenant id (tid); personal Microsoft accounts have their own fixed tenant.
    provider_tenant_id: str | None = None


@dataclass(frozen=True)
class Address:
    address: str
    name: str | None = None


@dataclass(frozen=True)
class ProviderMessage:
    provider_message_id: str
    internet_message_id: str | None
    conversation_id: str | None
    is_draft: bool
    folder_id: str
    subject: str
    body_preview: str
    from_: Address | None
    to: tuple[Address, ...] = ()
    cc: tuple[Address, ...] = ()
    # Only known for sent mail.
    bcc: tuple[Address, ...] = ()
    sent_at: datetime | None = None
    received_at: datetime | None = None
    web_link: str | None = None
    has_attachments: bool = False
    body_text: str | None = None
    # A small subset used to classify auto-replies and bounces (Auto-Submitted, ...).
    headers: dict[str, str] | None = None
    # Outlook's message class (PidTagMessageClass, `String 0x001A`), fetched with the
    # headers: `IPM.Note.Rules.OofTemplate.Microsoft` is an out-of-office reply and
    # `REPORT.IPM.Note.NDR` a bounce, even when the headers are missing (#89).
    message_class: str | None = None


@dataclass(frozen=True)
class MailFolder:
    """A folder in the user's mailbox (#83). `id` is the immutable folder id; `well_known`
    is `inbox`, `sentitems`, `deleteditems` or `junkemail` for those, else None."""

    id: str
    name: str
    parent_id: str | None = None
    well_known: str | None = None


@dataclass(frozen=True)
class MessagePage:
    messages: tuple[ProviderMessage, ...]
    removed_ids: tuple[str, ...] = ()
    # Opaque: the Graph nextLink while `has_more`, later a Gmail page token.
    next_cursor: str | None = None
    has_more: bool = False
    # Once a folder is listed to the end: where the next run continues for changes only
    # (the Graph deltaLink, later a Gmail historyId). None for non-delta listings.
    delta_cursor: str | None = None


@dataclass(frozen=True)
class DraftInput:
    to: tuple[Address, ...]
    subject: str
    body_html: str
    body_text: str
    cc: tuple[Address, ...] = ()
    # The CRM draft's id, written into the provider draft to find it again.
    correlation_id: str = ""
    # A mail folder to create the draft in instead of Drafts ("CRM-utskick", #144). It is
    # still an unsent draft.
    folder_id: str | None = None


@dataclass(frozen=True)
class DraftAttachment:
    """A file to attach to a draft (#122: the quote's PDF)."""

    name: str
    content_type: str
    content: bytes = field(repr=False)


@dataclass(frozen=True)
class CreatedDraft:
    provider_message_id: str
    web_link: str | None = None
    created_at: datetime | None = None
    # What send detection (#81) matches a sent message on.
    internet_message_id: str | None = None
    conversation_id: str | None = None
    # The subject the provider gave the draft (a reply's "SV: ..." prefix, #92); None
    # when it is the one the CRM asked for.
    subject: str | None = None
    # Whether the draft has attachments; None when the provider did not say (#122: a
    # draft found again after a timeout must have its PDF, or it is made again).
    has_attachments: bool | None = None


@dataclass(frozen=True)
class DraftLink:
    url: str
    opens_in_edit_mode: bool


@dataclass(frozen=True)
class ComposeUrl:
    """A draft that is only a link (#124): the provider's web compose window, prefilled.
    `body_in_url` is False when the text did not fit and the UI copies it instead. A link
    still too long leaves out recipients (`missing_recipients`) and maybe the subject
    (`subject_in_url` False): the UI tells the member to add them by hand."""

    kind: Literal["compose_url"]
    url: str
    body_in_url: bool
    subject_in_url: bool = True
    missing_recipients: tuple[str, ...] = ()


@dataclass(frozen=True)
class ProviderContext:
    """Which mailbox a call is for, and a fresh access token for it."""

    mail_account_id: str
    access_token: str = field(repr=False)


@runtime_checkable
class MailProvider(Protocol):
    """Connect, sync and drafts. Deliberately nothing that sends (R1)."""

    id: ProviderId
    # Whether `add_attachments` works (#122). Without it the UI offers the PDF for download
    # ("Bilagan kan inte bifogas automatiskt").
    supports_attachments: bool

    # Connect (#69, #70)
    def build_authorization_url(
        self,
        state: str,
        code_challenge: str,
        redirect_uri: str,
        login_hint: str | None = None,
        scopes: tuple[str, ...] | None = None,
    ) -> str: ...

    async def exchange_code(
        self, code: str, code_verifier: str, redirect_uri: str
    ) -> tuple[ProviderTokenSet, MailboxProfile]: ...

    async def refresh(self, refresh_token: str) -> ProviderTokenSet: ...

    # Sync (#76)
    async def list_messages(
        self,
        ctx: ProviderContext,
        folder_id: str,
        cursor: str | None,
        since: datetime | None,
    ) -> MessagePage: ...

    async def list_history(
        self,
        ctx: ProviderContext,
        folder_id: str,
        cursor: str | None,
        since: datetime | None,
    ) -> MessagePage:
        """A plain (non-delta) listing, newest first: the backfill of a newly linked
        organization (#76), which a delta cursor cannot replay."""
        ...

    async def list_folders(self, ctx: ProviderContext) -> list[MailFolder]:
        """The mailbox's folder tree (#83), parents before children."""
        ...

    async def search_messages(
        self, ctx: ProviderContext, address: str, cursor: str | None
    ) -> MessagePage:
        """Every message (any folder) with `address` as a participant, newest first: the
        history backfill for a contact's address (#79)."""
        ...

    async def get_message(
        self,
        ctx: ProviderContext,
        provider_message_id: str,
        include_body: bool = False,
        include_headers: bool = False,
    ) -> ProviderMessage: ...

    # Drafts (#74)
    async def create_draft(self, ctx: ProviderContext, draft: DraftInput) -> CreatedDraft: ...

    async def create_reply_draft(
        self, ctx: ProviderContext, message_id: str, draft: DraftInput
    ) -> CreatedDraft:
        """A reply draft in the thread of `message_id` (#92), addressed to `draft.to`
        (never the original sender: a reply to one's own sent item would go to oneself),
        with `draft.body_html` above the quoted thread. The provider sets the subject.
        Only a draft: the person sends it from their mail client (R1)."""
        ...

    async def find_draft(
        self, ctx: ProviderContext, correlation_id: str, folder_id: str | None = None
    ) -> CreatedDraft | None:
        """The draft created earlier with this correlation id, if it is still among the
        mailbox's drafts (or in `folder_id`): a retry after a timeout looks here before
        creating again."""
        ...

    async def ensure_folder(self, ctx: ProviderContext, display_name: str) -> str:
        """The id of the top-level mail folder with this name, created if there is none
        ("CRM-utskick", #144)."""
        ...

    async def get_draft_status(self, ctx: ProviderContext, draft: CreatedDraft) -> DraftStatus: ...

    async def get_draft_link(self, ctx: ProviderContext, draft: CreatedDraft) -> DraftLink: ...

    async def add_attachments(
        self, ctx: ProviderContext, draft: CreatedDraft, attachments: list[DraftAttachment]
    ) -> None:
        """Attach files to a draft the CRM just created (#122). Raises on failure; the
        caller then deletes the half-made draft."""
        ...

    async def delete_draft(self, ctx: ProviderContext, draft: CreatedDraft) -> None:
        """Delete a draft the CRM created (a half-made one, #122). Missing is fine."""
        ...


@runtime_checkable
class ComposeUrlProvider(Protocol):
    """A provider whose drafts are a prefilled web compose window (#124: Gmail). It needs
    no mailbox connection, no scope and no token, so it has none of `MailProvider`'s
    connect and sync methods; the capabilities say what the UI cannot expect. Nothing
    that sends (R1), as for `MailProvider`."""

    id: ProviderId
    # A draft the provider stores and the CRM can find again (Outlook): never here.
    supports_server_drafts: bool
    supports_attachments: bool
    # Whether the CRM can see the send and the reply by itself.
    supports_reply_detection: bool

    def create_draft(self, draft: DraftInput, account_email: str | None = None) -> ComposeUrl:
        """The compose window for `draft`, signed in as `account_email` when given."""
        ...
