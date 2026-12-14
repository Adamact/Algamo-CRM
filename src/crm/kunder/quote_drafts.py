"""**Förbered e-post** on a quote (#121): the quote's email as a draft in the member's own
mail program. The CRM never sends (R1): the member reads the draft and presses Send.
Preparing a draft does not change the quote's status ("Markera som skickad" does).

    answer = await prepare_quote_draft(ctx, settings, quote_id, open_anyway=False)

1. The quote must be this organization's and live (404), and its Kontaktperson set (422
   `no_contact`), live (422 `contact_deleted`), contactable (409 `do_not_contact`) and
   with an address (422 `no_email`).
2. To = the Kontaktperson's primary address; subject and body from the template "Offert"
   (crm.kunder.quote_templates) with `{offert.nummer}`, `{offert.rubrik}` and
   `{offert.giltig_till}`. Variables without a value are a 409 `missing_values` unless
   `open_anyway` ("Saknar värde: … Öppna ändå?").
3. The draft goes through MAIL (`crm.mail.drafts.prepare`, then `create_in_mailbox`), so
   it is created only through the provider's `create_draft` (`POST /me/messages` with
   Mail.ReadWrite) and opened by its `webLink`. Without a linked mailbox, or with
   **Öppna utkast i** set to something else: the `mailto:` link or the `.eml` file
   (`X-Unsent: 1`) and the copyable text. An expired sign-in falls back the same way with
   `reconnect: true`.

With a PDF on the quote (#122) the button is "Förbered e-post med offert": the current
version is attached to the Outlook draft, or is part of the message appended to an IMAP
Drafts folder (#126, one APPEND, nothing half-made). A failed attachment deletes the half-made draft
(502 `attachment_failed`); one that could not be deleted then is deleted by the next try.
The `.eml`, `mailto:` and copy fallbacks cannot carry it: the answer's `attachment` then
has `attached: false` and the UI offers "Ladda ner PDF".

The answer has the shape of "Öppna utkast" (crm.follow_ups.drafts), so the UI opens both
the same way. The draft row names the quote (`email_drafts.quote_id`): the quote's
Historik shows "förberedde e-post" (never "skickade"); the audit log has
`email_draft.created` and `quote.draft_prepared`.
"""

import uuid
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from crm.attachments import service as attachments
from crm.audit.service import log_audit
from crm.core.config import Settings
from crm.core.errors import ApiError
from crm.follow_ups.drafts import (
    OUTLOOK,
    can_contact,
    fallback_method,
    own_mailbox,
    server_method,
)
from crm.kunder import quote_templates, quotes
from crm.kunder.timeline_children import ChildEvent, Description, register_child_timeline_source
from crm.mail import drafts as mail_drafts
from crm.mail import preferences
from crm.mail.provider import Address, DraftAttachment
from crm.mail.registry import get_mail_provider
from crm.mail.templates import TemplateValues, render_template
from crm.tenant.context import OrgContext
from crm.tenant.tx import Connection, org_tx

Row = dict[str, Any]


@dataclass
class _Plan:
    row: Row
    account: UUID | None
    reconnect: bool
    missing: list[str] = field(default_factory=list)
    to: list[Address] = field(default_factory=list)
    cc: list[Address] = field(default_factory=list)
    # The PDF that goes with the Outlook draft (#122).
    attach: bool = False


async def _recipient(conn: Connection, ctx: OrgContext, quote: Row) -> tuple[Row, str]:
    if quote["contact_person_id"] is None:
        raise ApiError(422, "no_contact")
    cur = await conn.execute(
        "select p.id, p.first_name, p.last_name, p.job_title, p.preferred_language,"
        " p.do_not_contact, c.name as company_name from people p"
        " left join companies c on c.organization_id = p.organization_id"
        " and c.id = p.company_id and c.deleted_at is null"
        " where p.organization_id = %s and p.id = %s and p.deleted_at is null",
        (ctx.org.id, quote["contact_person_id"]),
    )
    contact = await cur.fetchone()
    if contact is None:
        raise ApiError(422, "contact_deleted")
    if not can_contact(contact):
        raise ApiError(409, "do_not_contact")
    cur = await conn.execute(
        "select email from person_emails where organization_id = %s and person_id = %s"
        " and deleted_at is null order by is_primary desc, created_at, id limit 1",
        (ctx.org.id, contact["id"]),
    )
    email = await cur.fetchone()
    if email is None:
        raise ApiError(422, "no_email")
    return dict(contact), email["email"]


async def _plan(
    conn: Connection,
    ctx: OrgContext,
    settings: Settings,
    quote_id: UUID,
    *,
    open_anyway: bool,
    fallback_only: bool,
    pdf: Row | None,
) -> _Plan:
    quote = await quotes.live_quote(conn, ctx, quote_id)
    contact, address = await _recipient(conn, ctx, quote)
    template, language = await quote_templates.pick_quote_template(
        conn, ctx.org.id, quote_templates.QUOTE, contact["preferred_language"],
        ctx.org.default_locale,
    )  # fmt: skip
    if template is not None:
        subject, body, template_id = template["subject"], template["body"], template["id"]
    else:
        builtin = quote_templates.builtin_template(quote_templates.QUOTE, language)
        subject, body, template_id = builtin.subject, builtin.body, None
    cur = await conn.execute(
        "select name from deals where organization_id = %s and id = %s",
        (ctx.org.id, quote["deal_id"]),
    )
    deal = await cur.fetchone()
    rendered = render_template(
        subject,
        body,
        TemplateValues(
            contact={k: contact[k] for k in ("first_name", "last_name", "job_title")},
            company={"name": contact["company_name"]} if contact["company_name"] else None,
            deal={"name": deal["name"]} if deal else None,
            sender={"name": ctx.user.display_name},
            organization={"name": ctx.org.name},
            extra={"language": language, "quote": quote_templates.quote_values(quote)},
        ),
    )
    missing = list(rendered.missing)
    if missing and not open_anyway:
        raise ApiError(409, "missing_values", details={"missing": missing})
    subject = rendered.subject[: mail_drafts.SUBJECT_LIMIT].strip() or quote["quote_number"]
    mailbox = await own_mailbox(conn, ctx)
    preference = await preferences.default_open_method(conn, ctx.org.id, ctx.user.id)
    wants_outlook = preference == OUTLOOK and mailbox is not None
    reconnect = fallback_only or (wants_outlook and mailbox["status"] != "active")
    account = mailbox["id"] if wants_outlook and not reconnect else None
    method = (
        server_method(mailbox)
        if account and mailbox is not None
        else fallback_method(preference, address, subject, rendered.body_text)
    )
    attach = pdf is not None and account is not None
    row, _made = await mail_drafts.prepare(
        conn,
        ctx,
        settings,
        mail_drafts.DraftRequest(
            draft_id=uuid.uuid4(),
            contact_id=contact["id"],
            to=(address,),
            cc=(),
            subject=subject,
            body_text=rendered.body_text,
            open_method=method,
            template_id=template_id,
            deal_id=quote["deal_id"],
            quote_id=quote_id,
            attachment_id=pdf["id"] if attach and pdf else None,
        ),
    )
    metadata: dict[str, Any] = {"draft_id": str(row["id"]), "open_method": method}
    if attach and pdf:
        metadata["attachment_id"] = str(pdf["id"])
        metadata["attachment_version"] = pdf["version"]
    await log_audit(
        conn, ctx, "quote.draft_prepared", target=(quotes.ENTITY, quote_id), metadata=metadata
    )
    plan = _Plan(dict(row), account, reconnect, missing, attach=attach)
    if account is not None:
        plan.to, plan.cc = await mail_drafts.recipients(conn, ctx, row)
    return plan


async def prepare_quote_draft(
    ctx: OrgContext, settings: Settings, quote_id: UUID, *, open_anyway: bool = False
) -> dict[str, Any]:
    """Prepare the quote's draft and say how to open it (see the module docstring)."""
    fallback_only = False
    # The quote's current PDF, decrypted before any draft row exists (#122): a missing
    # file fails here, not halfway through.
    async with org_tx(ctx) as conn:
        await quotes.live_quote(conn, ctx, quote_id)
        pdf = await attachments.current_pdf(conn, ctx.org.id, quote_id)
    files: list[DraftAttachment] = []
    provider = get_mail_provider("microsoft", settings)
    async with org_tx(ctx) as conn:
        mailbox = await own_mailbox(conn, ctx)
    # An IMAP draft (#126) carries the PDF in the appended message itself.
    imap = mailbox is not None and mailbox["provider"] == "imap"
    if pdf is not None and (imap or getattr(provider, "supports_attachments", False)):
        content = await attachments.read_content(settings, pdf)
        files = [DraftAttachment(pdf["file_name"], pdf["content_type"], content)]
    # Earlier tries whose attachment failed and whose half-made draft could not be deleted
    # then: out of the member's Utkast before a new draft is made.
    async with org_tx(ctx) as conn:
        cur = await conn.execute(
            "select id, mail_account_id from email_drafts where organization_id = %s"
            " and quote_id = %s and user_id = %s and status = 'unknown'"
            " and status_reason = 'attachment_failed' and mail_account_id is not null",
            (ctx.org.id, quote_id, ctx.user.id),
        )
        half_made = [dict(row) for row in await cur.fetchall()]
    for leftover in half_made:
        await mail_drafts.discard_half_made(ctx, settings, leftover)
    while True:
        # A short transaction; the provider is called after its commit, never inside it.
        async with org_tx(ctx) as conn:
            plan = await _plan(
                conn,
                ctx,
                settings,
                quote_id,
                open_anyway=open_anyway,
                fallback_only=fallback_only,
                pdf=pdf if files else None,
            )
        row = plan.row
        if plan.account is not None:
            try:
                row = await mail_drafts.create_in_mailbox(
                    ctx, settings, row, plan.to, plan.cc, retry=False,
                    attachments=files if plan.attach else None,
                )  # fmt: skip
            except ApiError as error:
                if error.code != "reauth" or fallback_only:
                    raise
                # The sign-in expired or was revoked (MAIL marked the row failed): fall back.
                fallback_only = True
                continue
        return {
            **mail_drafts.result(ctx, row),
            "reused": False,
            "missing": plan.missing,
            "reconnect": plan.reconnect,
            "attachment": (
                {
                    "id": str(pdf["id"]),
                    "file_name": pdf["file_name"],
                    "version": pdf["version"],
                    "download_url": attachments.download_path(ctx, pdf["id"]),
                    "attached": plan.attach,
                }
                if pdf is not None
                else None
            ),
        }


# --- the quote's Historik ----------------------------------------------------------------------


async def _describe_draft(conn: Connection, event: ChildEvent) -> Description | None:
    # Only a draft that exists: one that is still being created or failed is not shown,
    # and neither is one whose PDF could not be attached (its draft is being removed).
    if (
        event.action != "created"
        or event.child.get("status") in ("pending", "failed")
        or event.child.get("status_reason") == "attachment_failed"
    ):
        return None
    params: dict[str, Any] = {"open_method": event.child.get("open_method")}
    if event.child.get("attachment_id"):
        cur = await conn.execute(
            "select version from attachments where organization_id = %s and id = %s",
            (event.child["organization_id"], event.child["attachment_id"]),
        )
        found = await cur.fetchone()
        if found is not None:
            return Description(
                "kunder.child.quoteDraftPreparedWithPdf", {**params, "version": found["version"]}
            )
    return Description("kunder.child.quoteDraftPrepared", params)


register_child_timeline_source("email_draft", "quote", "quote_id", _describe_draft)
