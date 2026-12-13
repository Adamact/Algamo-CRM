"""Prepared emails (#74): the CRM writes the email, a person sends it (R1).

A draft is prepared for one contact and opened one of five ways:

- `outlook_web`: a draft in the member's own Outlook (Microsoft Graph, Mail.ReadWrite),
  opened through its web link;
- `gmail`: a prefilled Gmail compose window (#124, crm.mail.google.compose): a link, no
  Google scope, no API draft;
- `imap_draft` (#126): a draft appended to the Drafts folder of the member's IMAP mailbox.
  There is no link (`kind: server_draft_no_link`): the member opens it in their own mail
  program. A request for `outlook_web` becomes this when the member's mailbox here is an
  IMAP one;
- `eml`, `mailto`, `clipboard`: no mailbox needed and no Graph call: a downloadable .eml
  file, a `mailto:` link or text to copy.

Every way writes an `email_drafts` row, so the timeline and send detection (#81) work the
same. Nothing here can send: the provider interface has no such method and the HTTP client
refuses send calls (#68).

The create call is idempotent on the client-generated `draft_id`:

1. `prepare` validates and inserts the row (`pending` for Outlook, `created` otherwise) in
   the request's transaction, or returns the row an earlier call with the same id made.
2. For Outlook, `create_in_mailbox` then talks to Graph outside any transaction. A retry
   (the row exists and is `pending`, `failed` or `unknown`) first looks the draft up by its
   correlation id, so a timeout after Graph created the draft never gives two drafts.
3. The outcome is stored: `created` with the provider ids, `failed` with a reason, or
   `unknown` when the call may or may not have reached Graph.
"""

import logging
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any
from uuid import UUID

import httpx
import psycopg
from psycopg import sql

from crm.audit.service import log_audit
from crm.core.config import Settings
from crm.core.errors import ApiError
from crm.core.text import is_email_address, normalize_email
from crm.gdpr.suppression import is_suppressed
from crm.mail import tokens
from crm.mail.entity import ENTITY
from crm.mail.google import compose as _gmail_compose  # noqa: F401 - registers "google"
from crm.mail.graph.client import GraphError
from crm.mail.mailto import build_mailto
from crm.mail.mime import build_mime_message, eml_filename
from crm.mail.provider import (
    Address,
    CreatedDraft,
    DraftAttachment,
    DraftInput,
    MailProvider,
    ProviderContext,
)
from crm.mail.registry import get_compose_provider, get_mail_provider
from crm.mail.templates.render import text_to_html
from crm.privacy.activity import touch_contact_activity
from crm.security.keyring import KeyringError, keyring_from_settings
from crm.tenant.context import OrgContext
from crm.tenant.tx import Connection, org_tx

logger = logging.getLogger("crm.mail.drafts")

OPEN_METHODS = ("outlook_web", "gmail", "imap_draft", "eml", "mailto", "clipboard")
# A draft in the member's own mailbox, made by the server.
SERVER_METHODS = ("outlook_web", "imap_draft")
FALLBACK_METHODS = ("eml", "mailto", "clipboard")
GMAIL = "gmail"
# Statuses a repeated create call tries again from (after looking the draft up).
RETRYABLE = ("pending", "failed", "unknown")
MAX_RECIPIENTS = 20
SUBJECT_LIMIT = 255
BODY_LIMIT = 20000
LIST_LIMIT = 50


@dataclass(frozen=True)
class DraftRequest:
    draft_id: UUID
    contact_id: UUID
    to: tuple[str, ...]
    cc: tuple[str, ...]
    subject: str
    body_text: str
    open_method: str
    template_id: UUID | None = None
    deal_id: UUID | None = None
    # The follow-up the draft answers (#92); send detection fulfils it (#89).
    follow_up_id: UUID | None = None
    # The quote it is the email of ("Förbered e-post", #121): the quote's Historik.
    quote_id: UUID | None = None
    # The PDF the draft carries ("Förbered e-post med offert", #122).
    attachment_id: UUID | None = None
    # The batch ("Utskick", #144) the draft is one of.
    batch_id: UUID | None = None
    # "Skapa utkast ändå" (#112): why a contact who objected is written to anyway, e.g.
    # "Svar på personens egen fråga". Never lifts a GDPR suppression.
    override_reason: str | None = None


OVERRIDE_REASON_LIMIT = 500


def invalid(field: str, reason: str = "invalid") -> ApiError:
    return ApiError(422, "invalid_field", details={"field": field, "reason": reason})


def _addresses(field: str, values: tuple[str, ...]) -> list[str]:
    cleaned = list(dict.fromkeys(normalize_email(v) for v in values))
    if len(cleaned) > MAX_RECIPIENTS:
        raise invalid(field, "too_many")
    for address in cleaned:
        if not is_email_address(address):
            raise invalid(field)
    return cleaned


async def get_draft(conn: Connection, ctx: OrgContext, draft_id: UUID) -> dict[str, Any] | None:
    cur = await conn.execute(
        "select * from email_drafts where organization_id = %s and id = %s and deleted_at is null",
        (ctx.org.id, draft_id),
    )
    return await cur.fetchone()


async def _live_contact(conn: Connection, ctx: OrgContext, contact_id: UUID) -> dict[str, Any]:
    cur = await conn.execute(
        "select id, company_id, do_not_contact from people"
        " where organization_id = %s and id = %s and deleted_at is null",
        (ctx.org.id, contact_id),
    )
    row = await cur.fetchone()
    if row is None:
        raise ApiError(404, "not_found")
    return row


async def _live(conn: Connection, ctx: OrgContext, table: str, record_id: UUID) -> None:
    # `table` is one of two literals below, never input.
    query = {
        "deals": "select 1 from deals where organization_id = %s and id = %s"
        " and deleted_at is null",
        "email_templates": "select 1 from email_templates where organization_id = %s"
        " and id = %s and deleted_at is null",
    }[table]
    cur = await conn.execute(query, (ctx.org.id, record_id))
    if await cur.fetchone() is None:
        raise ApiError(404, "not_found")


async def _address_owners(
    conn: Connection, ctx: OrgContext, addresses: list[str]
) -> dict[str, dict[str, Any]]:
    """Live contacts of this organization by address: id, name and "Kontakta inte"."""
    if not addresses:
        return {}
    cur = await conn.execute(
        "select e.email, p.id as contact_id, p.first_name, p.last_name, p.do_not_contact"
        " from person_emails e join people p"
        " on p.id = e.person_id and p.organization_id = e.organization_id"
        " where e.organization_id = %s and e.email = any(%s)"
        " and e.deleted_at is null and p.deleted_at is null",
        (ctx.org.id, addresses),
    )
    return {row["email"]: row for row in await cur.fetchall()}


async def _linked_mailbox(
    conn: Connection, ctx: OrgContext, providers: tuple[str, ...] = ("microsoft",)
) -> dict[str, Any]:
    """The caller's own mailbox with an active link in this organization: Outlook first,
    then (with `providers` naming it) an IMAP mailbox (#126)."""
    cur = await conn.execute(
        "select a.id, a.status, a.provider from mail_account_org_links l join mail_accounts a"
        " on a.id = l.mail_account_id"
        " where l.organization_id = %s and l.user_id = %s and l.status = 'active'"
        " and l.deleted_at is null and a.user_id = %s and a.provider = any(%s)"
        " and a.deleted_at is null order by a.provider = 'microsoft' desc, l.created_at limit 1",
        (ctx.org.id, ctx.user.id, ctx.user.id, list(providers)),
    )
    row = await cur.fetchone()
    if row is None:
        raise ApiError(409, "mailbox_not_linked")
    if row["status"] != "active":
        raise ApiError(409, "reauth")
    return row


linked_mailbox = _linked_mailbox


async def prepare(
    conn: Connection, ctx: OrgContext, settings: Settings, request: DraftRequest
) -> tuple[dict[str, Any], bool]:
    """Validate and insert the draft row, in the caller's transaction. Returns the row
    and whether this call made it (False: an earlier call with the same id did)."""
    existing = await get_draft(conn, ctx, request.draft_id)
    if existing is not None:
        if existing["user_id"] != ctx.user.id:
            raise ApiError(409, "draft_id_conflict")
        return existing, False
    if request.open_method not in OPEN_METHODS:
        raise invalid("open_method")
    subject = " ".join(request.subject.split())
    if not subject or len(subject) > SUBJECT_LIMIT:
        raise invalid("subject", "too_long" if subject else "required")
    if not request.body_text.strip() or len(request.body_text) > BODY_LIMIT:
        raise invalid("body_text", "too_long" if request.body_text.strip() else "required")

    contact = await _live_contact(conn, ctx, request.contact_id)
    to = _addresses("to", request.to)
    cc = [a for a in _addresses("cc", request.cc) if a not in to]
    if not to:
        raise invalid("to", "required")
    owners = await _address_owners(conn, ctx, [*to, *cc])
    if any(owners.get(a, {}).get("contact_id") != contact["id"] for a in to):
        raise invalid("to", "not_contact_email")
    # A Cc must be a contact of this organization; anything else (another
    # organization's contact included) does not exist here.
    if any(a not in owners for a in cc):
        raise ApiError(404, "not_found")
    if request.deal_id is not None:
        await _live(conn, ctx, "deals", request.deal_id)
    if request.template_id is not None:
        await _live(conn, ctx, "email_templates", request.template_id)

    # The GDPR suppression list (#116): an erased person's address, never prepared.
    for address in (*to, *cc):
        if await is_suppressed(conn, settings, ctx.org.id, address):
            raise ApiError(409, "email_suppressed")
    # "Kontakta inte" (#111): an objection is absolute (GDPR art. 21), but the person may
    # need an answer to their own question (#112). The recipient can be written to with a
    # reason; a Cc who objected cannot.
    if any(owners[a]["do_not_contact"] for a in cc):
        raise ApiError(409, "do_not_contact")
    override = " ".join((request.override_reason or "").split()) or None
    if override is not None and len(override) > OVERRIDE_REASON_LIMIT:
        raise invalid("override_reason", "too_long")
    if contact["do_not_contact"] and override is None:
        raise ApiError(409, "do_not_contact", details={"overridable": True})
    if not contact["do_not_contact"]:
        override = None

    mail_account_id = None
    method = request.open_method
    if method in SERVER_METHODS:
        mailbox = await _linked_mailbox(conn, ctx, ("microsoft", "imap"))
        mail_account_id = mailbox["id"]
        method = "imap_draft" if mailbox["provider"] == "imap" else "outlook_web"
    try:
        # A savepoint: a refused insert must not abort the request's transaction.
        async with conn.transaction():
            cur = await conn.execute(
                "insert into email_drafts (id, organization_id, user_id, mail_account_id,"
                " contact_id, company_id, deal_id, template_id, to_addresses, cc_addresses,"
                " subject, body_text, open_method, status, created_by_user_id,"
                " updated_by_user_id, follow_up_id, dnc_override_reason, quote_id, attachment_id,"
                " batch_id)"
                " values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,"
                " %s, %s, %s)"
                " returning *",
                (
                    request.draft_id,
                    ctx.org.id,
                    ctx.user.id,
                    mail_account_id,
                    contact["id"],
                    contact["company_id"],
                    request.deal_id,
                    request.template_id,
                    to,
                    cc,
                    subject,
                    request.body_text,
                    method,
                    "pending" if method in SERVER_METHODS else "created",
                    ctx.user.id,
                    ctx.user.id,
                    request.follow_up_id,
                    override,
                    request.quote_id,
                    request.attachment_id,
                    request.batch_id,
                ),
            )
            row = await cur.fetchone()
    except psycopg.errors.UniqueViolation:
        # The id is taken: by a concurrent call, or by a draft this caller cannot see.
        raise ApiError(409, "draft_id_conflict") from None
    assert row is not None  # noqa: S101 - insert ... returning
    metadata: dict[str, Any] = {
        "contact_id": str(contact["id"]),
        "template_id": str(request.template_id) if request.template_id else None,
        "open_method": method,
    }
    if request.follow_up_id is not None:
        metadata["follow_up_id"] = str(request.follow_up_id)
    if request.quote_id is not None:
        metadata["quote_id"] = str(request.quote_id)
    if request.batch_id is not None:
        metadata["batch_id"] = str(request.batch_id)
    await log_audit(conn, ctx, "email_draft.created", target=(ENTITY, row["id"]), metadata=metadata)
    if override is not None:
        await log_audit(
            conn,
            ctx,
            "privacy.dnc_override",
            target=("person", contact["id"]),
            metadata={"draft_id": str(row["id"])},
        )
    await touch_contact_activity(conn, ctx.org.id, contact["id"])
    return row, True


async def recipients(
    conn: Connection, ctx: OrgContext, row: dict[str, Any]
) -> tuple[list[Address], list[Address]]:
    """The draft's To and Cc with the contacts' names as display names."""
    owners = await _address_owners(conn, ctx, [*row["to_addresses"], *row["cc_addresses"]])

    def address(value: str) -> Address:
        owner = owners.get(value) or {}
        name = " ".join(p for p in (owner.get("first_name"), owner.get("last_name")) if p)
        return Address(address=value, name=name or None)

    return [address(a) for a in row["to_addresses"]], [address(a) for a in row["cc_addresses"]]


async def _store(ctx: OrgContext, draft_id: UUID, **values: Any) -> dict[str, Any]:
    assignments = sql.SQL(", ").join(
        sql.SQL("{} = %s").format(sql.Identifier(column)) for column in values
    )
    async with org_tx(ctx) as conn:
        cur = await conn.execute(
            sql.SQL(
                "update email_drafts set {}, updated_by_user_id = %s"
                " where organization_id = %s and id = %s returning *"
            ).format(assignments),
            (*values.values(), ctx.user.id, ctx.org.id, draft_id),
        )
        row = await cur.fetchone()
    if row is None:
        raise ApiError(404, "not_found")
    return row


def _failure(error: GraphError) -> tuple[str, str]:
    """(status, status_reason) for a Graph error."""
    if error.status == 401:
        return "failed", "unauthorized"
    if error.status == 403:
        return "failed", "forbidden"
    if error.status == 404:
        return "failed", "mailbox_not_found"
    if error.status == 429:
        return "failed", "throttled"
    if error.status >= 500:
        # Graph may have created the draft before failing: a retry looks first.
        return "unknown", "provider_unavailable"
    return "failed", "provider_error"


class _AttachmentFailed(Exception):
    """Attaching failed after the draft was created (#122)."""

    def __init__(
        self, provider: MailProvider, provider_ctx: ProviderContext, created: CreatedDraft
    ) -> None:
        super().__init__("attaching to the draft failed")
        self.provider = provider
        self.provider_ctx = provider_ctx
        self.created = created


async def create_in_mailbox(
    ctx: OrgContext,
    settings: Settings,
    row: dict[str, Any],
    to: list[Address],
    cc: list[Address],
    *,
    retry: bool,
    reply_to: str | None = None,
    attachments: list[DraftAttachment] | None = None,
    folder_id: str | None = None,
) -> dict[str, Any]:
    """Create the Outlook draft for a `pending` row (or find the one an earlier call
    made) and store the outcome. Runs outside any transaction. With `reply_to` (a
    provider message id in this mailbox, #92) the draft is a reply in that message's
    thread; if that message is gone (404) it is a new draft after all.

    With `attachments` (#122) they are added right after the draft is created. If that
    fails, the half-made draft is deleted and the row is `failed` (`attachment_failed`;
    502 "Bilagan kunde inte bifogas - försök igen"); if even the deletion fails it is
    `unknown`, and the next draft for the same record deletes it first
    (`discard_half_made`), so no draft without its PDF stays in the mailbox. A retry of
    this row that finds its draft without attachments deletes it and starts again.

    With `folder_id` (#144, "CRM-utskick") the draft is made, and looked for, in that
    folder. A Graph throttling answer keeps its Retry-After in the error's details
    (`retry_after`, seconds) for the batch job's backoff.

    An `imap_draft` row (#126) is appended to the member's IMAP Drafts folder instead
    (`_create_in_imap`); a reply thread and a folder do not apply there."""
    if row["open_method"] == "imap_draft":
        return await _create_in_imap(
            ctx, settings, row, to, cc, retry=retry, attachments=attachments
        )
    provider = get_mail_provider("microsoft", settings)
    draft_id: UUID = row["id"]
    draft = DraftInput(
        to=tuple(to),
        cc=tuple(cc),
        subject=row["subject"],
        body_html=text_to_html(row["body_text"]),
        body_text=row["body_text"],
        correlation_id=str(draft_id),
        folder_id=folder_id,
    )

    async def attempt(force_refresh: bool, look_first: bool) -> tuple[CreatedDraft, str]:
        token = await tokens.get_valid_access_token(
            ctx.db,
            settings,
            provider,
            ctx.user.id,
            row["mail_account_id"],
            force_refresh=force_refresh,
        )
        provider_ctx = ProviderContext(str(row["mail_account_id"]), token)
        created = (
            await provider.find_draft(provider_ctx, str(draft_id), folder_id)
            if look_first
            else None
        )
        if created is not None and attachments and created.has_attachments is False:
            await provider.delete_draft(provider_ctx, created)
            created = None
        fresh = created is None
        if created is None and reply_to is not None:
            try:
                created = await provider.create_reply_draft(provider_ctx, reply_to, draft)
            except GraphError as error:
                if error.status != 404:
                    raise
        if created is None:
            created = await provider.create_draft(provider_ctx, draft)
        if fresh and attachments:
            try:
                await provider.add_attachments(provider_ctx, created, attachments)
            except (GraphError, httpx.HTTPError) as error:
                raise _AttachmentFailed(provider, provider_ctx, created) from error
        link = await provider.get_draft_link(provider_ctx, created)
        return created, link.url

    try:
        try:
            created, url = await attempt(False, retry)
        except GraphError as error:
            if error.status != 401:
                raise
            # The token looked valid but was refused: refresh once and try again.
            created, url = await attempt(True, True)
    except _AttachmentFailed as failure:
        status = "failed"
        try:
            await failure.provider.delete_draft(failure.provider_ctx, failure.created)
        except (GraphError, httpx.HTTPError):
            # The draft may still be there: a retry looks it up and replaces it.
            status = "unknown"
        await _store(ctx, draft_id, status=status, status_reason="attachment_failed")
        logger.warning("could not attach to a draft", extra={"reason": "attachment_failed"})
        raise ApiError(502, "attachment_failed") from None
    except tokens.MailReauthRequired:
        await _store(ctx, draft_id, status="failed", status_reason="needs_reauth")
        raise ApiError(409, "reauth") from None
    except tokens.MailTokenUnavailable:
        await _store(ctx, draft_id, status="failed", status_reason="token_unavailable")
        raise ApiError(503, "mailbox_unavailable") from None
    except GraphError as error:
        status, reason = _failure(error)
        await _store(ctx, draft_id, status=status, status_reason=reason)
        logger.warning("could not create a draft", extra={"reason": reason})
        if reason == "unauthorized":
            raise ApiError(409, "reauth") from None
        details: dict[str, Any] = {"reason": reason}
        if error.retry_after is not None:
            details["retry_after"] = error.retry_after
        raise ApiError(502, "draft_failed", details=details) from None
    except httpx.HTTPError:
        # A timeout or a broken connection: the draft may exist in the mailbox.
        await _store(ctx, draft_id, status="unknown", status_reason="timeout")
        logger.warning("could not create a draft", extra={"reason": "timeout"})
        raise ApiError(504, "mailbox_unavailable") from None
    stored: dict[str, Any] = {
        "status": "created",
        "status_reason": None,
        "provider_message_id": created.provider_message_id,
        "internet_message_id": created.internet_message_id,
        "conversation_id": created.conversation_id,
        "web_link": url,
    }
    # A reply's subject is the provider's ("SV: ..."): what the person will send.
    subject = " ".join((created.subject or "").split())[:SUBJECT_LIMIT]
    if subject:
        stored["subject"] = subject
    return await _store(ctx, draft_id, **stored)


async def _create_in_imap(
    ctx: OrgContext,
    settings: Settings,
    row: dict[str, Any],
    to: list[Address],
    cc: list[Address],
    *,
    retry: bool,
    attachments: list[DraftAttachment] | None,
) -> dict[str, Any]:
    """APPEND the draft to the member's IMAP Drafts folder (#126), with its attachments in
    the same message. A retry looks for the correlation header first, so a timeout after
    the server stored the draft never gives two. Failures as for Outlook: a refused
    password is `reauth` (and the mailbox needs a new password), a lost connection
    `unknown`. The mailbox's lock is held throughout (one IMAP connection per account,
    crm.mail.imap.lock): a running poll is waited for, briefly; still busy, the row is
    `failed` (`mailbox_busy`) and the call answers 503 `mailbox_unavailable`."""
    from crm.mail.imap import service as imap_service
    from crm.mail.imap.client import ImapError
    from crm.mail.imap.lock import MailboxBusy, session_lock
    from crm.mail.providers.imap import ImapProvider

    draft_id: UUID = row["id"]
    try:
        keyring = keyring_from_settings(settings)
        async with org_tx(ctx) as conn:
            account, mailbox = await imap_service.load_mailbox(
                conn, keyring, ctx.user.id, row["mail_account_id"]
            )
    except (KeyringError, ApiError):
        await _store(ctx, draft_id, status="failed", status_reason="token_unavailable")
        raise ApiError(503, "mailbox_unavailable") from None
    if account["status"] != "active":
        await _store(ctx, draft_id, status="failed", status_reason="needs_reauth")
        raise ApiError(409, "reauth")
    mailbox = replace(mailbox, display_name=ctx.user.display_name or None)
    provider = ImapProvider(settings)
    draft = DraftInput(
        to=tuple(to),
        cc=tuple(cc),
        subject=row["subject"],
        body_html=text_to_html(row["body_text"]),
        body_text=row["body_text"],
        correlation_id=str(draft_id),
    )
    try:
        async with session_lock(settings, row["mail_account_id"]):
            created = await provider.find_draft(mailbox, str(draft_id)) if retry else None
            if created is None:
                created = await provider.create_draft(mailbox, draft, attachments or ())
    except MailboxBusy:
        await _store(ctx, draft_id, status="failed", status_reason="mailbox_busy")
        logger.warning("could not create an imap draft", extra={"reason": "mailbox_busy"})
        raise ApiError(
            503,
            "mailbox_unavailable",
            details={"reason": "mailbox_busy"},
            headers={"Retry-After": "15"},
        ) from None
    except ImapError as error:
        if error.code == "auth_failed":
            async with org_tx(ctx) as conn:
                await imap_service.mark_auth_failed(conn, ctx.user.id, row["mail_account_id"])
            await _store(ctx, draft_id, status="failed", status_reason="needs_reauth")
            raise ApiError(409, "reauth") from None
        if error.code in ("timeout", "unreachable", "protocol"):
            # The server may have stored it before the connection broke: a retry looks.
            await _store(ctx, draft_id, status="unknown", status_reason="timeout")
            logger.warning("could not create an imap draft", extra={"reason": error.code})
            raise ApiError(504, "mailbox_unavailable") from None
        reason = "drafts_folder_missing" if error.code == "folder_missing" else "provider_error"
        await _store(ctx, draft_id, status="failed", status_reason=reason)
        logger.warning("could not create an imap draft", extra={"reason": error.code})
        raise ApiError(502, "draft_failed", details={"reason": reason}) from None
    return await _store(
        ctx,
        draft_id,
        status="created",
        status_reason=None,
        provider_message_id=created.provider_message_id,
        internet_message_id=created.internet_message_id,
        conversation_id=created.conversation_id,
        web_link=None,
    )


async def discard_half_made(ctx: OrgContext, settings: Settings, row: dict[str, Any]) -> bool:
    """A draft whose attachment failed and that could not be deleted then (`unknown`,
    `attachment_failed`, #122) is still in the member's Utkast without its PDF: delete it
    now and make the row `failed`. Best effort, and never in the way of the new draft: if
    the mailbox cannot be reached, the row stays `unknown` for the next call. True when
    the row is settled."""
    provider = get_mail_provider("microsoft", settings)
    draft_id: UUID = row["id"]
    try:
        token = await tokens.get_valid_access_token(
            ctx.db, settings, provider, ctx.user.id, row["mail_account_id"]
        )
        provider_ctx = ProviderContext(str(row["mail_account_id"]), token)
        found = await provider.find_draft(provider_ctx, str(draft_id))
        if found is not None and found.has_attachments is True:
            # The attachment arrived after all (only its answer was lost): a whole draft.
            await _store(
                ctx,
                draft_id,
                status="created",
                status_reason=None,
                provider_message_id=found.provider_message_id,
                internet_message_id=found.internet_message_id,
                conversation_id=found.conversation_id,
                web_link=found.web_link,
            )
            return True
        if found is not None:
            await provider.delete_draft(provider_ctx, found)
    except (
        tokens.MailReauthRequired,
        tokens.MailTokenUnavailable,
        ApiError,
        GraphError,
        httpx.HTTPError,
    ):
        logger.warning("could not remove a half-made draft", extra={"draft_id": str(draft_id)})
        return False
    await _store(ctx, draft_id, status="failed")
    return True


def eml_path(org_slug: str, draft_id: UUID) -> str:
    return f"/api/o/{org_slug}/mail/drafts/{draft_id}/eml"


def result(ctx: OrgContext, row: dict[str, Any]) -> dict[str, Any]:
    """What the create call answers, for a first call and for a repeated one alike."""
    out: dict[str, Any] = {
        "draft_id": str(row["id"]),
        "status": row["status"],
        "status_reason": row["status_reason"],
        "open_method": row["open_method"],
    }
    if row["open_method"] == "outlook_web":
        out["url"] = row["web_link"]
        return out
    if row["open_method"] == GMAIL:
        out.update(gmail_compose(ctx, row))
    mailto = build_mailto(
        row["to_addresses"], row["cc_addresses"], row["subject"], row["body_text"]
    )
    out["eml_url"] = eml_path(ctx.org.slug, row["id"])
    out["mailto_url"] = mailto
    out["mailto_reason"] = None if mailto else "too_long"
    if row["open_method"] == "imap_draft":
        # In the member's IMAP Drafts folder, with nothing to link to (#126): "Utkastet
        # ligger i mappen Utkast i ditt e-postprogram", the mailto link as a fallback.
        out["kind"] = "server_draft_no_link"
    out["clipboard"] = {
        "subject_line": f"Ämne: {row['subject']}",
        "body": row["body_text"],
        "recipients": ", ".join(row["to_addresses"]),
        "cc": ", ".join(row["cc_addresses"]),
    }
    return out


def gmail_compose(ctx: OrgContext, row: dict[str, Any]) -> dict[str, Any]:
    """**Öppna i Gmail** (#124): the compose window's link for the member's own Google
    account (the CRM account's address, which Google sign-in verified). `gmail_body_in_url`
    False: the text did not fit, the UI copies it ("Texten är kopierad - klistra in den
    i mejlet"). `gmail_missing_recipients` and `gmail_subject_in_url` False: not even the
    recipients and the subject fit, the UI says what to add by hand."""
    composed = get_compose_provider("google").create_draft(
        DraftInput(
            to=tuple(Address(a) for a in row["to_addresses"]),
            cc=tuple(Address(a) for a in row["cc_addresses"]),
            subject=row["subject"],
            body_html=text_to_html(row["body_text"]),
            body_text=row["body_text"],
            correlation_id=str(row["id"]),
        ),
        account_email=ctx.user.email,
    )
    return {
        "gmail_url": composed.url,
        "gmail_body_in_url": composed.body_in_url,
        "gmail_subject_in_url": composed.subject_in_url,
        "gmail_missing_recipients": list(composed.missing_recipients),
    }


def eml_file(row: dict[str, Any], to: list[Address], cc: list[Address]) -> tuple[bytes, str]:
    """The .eml bytes and the download's filename."""
    message = build_mime_message(
        to=to,
        cc=cc,
        subject=row["subject"],
        body_text=row["body_text"],
        body_html=text_to_html(row["body_text"]),
        draft_id=str(row["id"]),
    )
    return message.as_bytes(), eml_filename(row["subject"])


def draft_out(ctx: OrgContext, row: dict[str, Any]) -> dict[str, Any]:
    """A draft in a list: every member of the organization sees it (drafts are CRM
    records), without the text; the link only for the member whose mailbox it is in."""
    return {
        "id": str(row["id"]),
        "user_id": str(row["user_id"]),
        "contact_id": str(row["contact_id"]),
        "company_id": str(row["company_id"]) if row["company_id"] else None,
        "deal_id": str(row["deal_id"]) if row["deal_id"] else None,
        "template_id": str(row["template_id"]) if row["template_id"] else None,
        "to": list(row["to_addresses"]),
        "cc": list(row["cc_addresses"]),
        "subject": row["subject"],
        "open_method": row["open_method"],
        "status": row["status"],
        "status_reason": row["status_reason"],
        "status_changed_at": row["status_changed_at"].isoformat(),
        "sent_at": row["sent_at"].isoformat() if row["sent_at"] else None,
        "match_method": row["match_method"],
        "created_at": row["created_at"].isoformat(),
        "url": row["web_link"] if row["user_id"] == ctx.user.id else None,
    }


async def list_drafts(
    conn: Connection, ctx: OrgContext, contact_id: UUID | None, since: datetime | None
) -> list[dict[str, Any]]:
    """The organization's newest drafts; with `contact_id`, those prepared for that live
    contact (404 unless the contact exists here)."""
    if contact_id is not None:
        await _live_contact(conn, ctx, contact_id)
    cur = await conn.execute(
        "select * from email_drafts where organization_id = %s"
        " and (%s::uuid is null or contact_id = %s) and deleted_at is null"
        " and (%s::timestamptz is null or created_at >= %s)"
        " order by created_at desc, id limit %s",
        (ctx.org.id, contact_id, contact_id, since, since, LIST_LIMIT),
    )
    return await cur.fetchall()
