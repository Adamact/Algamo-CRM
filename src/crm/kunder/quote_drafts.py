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

The answer has the shape of "Öppna utkast" (crm.follow_ups.drafts), so the UI opens both
the same way. The draft row names the quote (`email_drafts.quote_id`): the quote's
Historik shows "förberedde e-post" (never "skickade"); the audit log has
`email_draft.created` and `quote.draft_prepared`.
"""

import uuid
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from crm.audit.service import log_audit
from crm.core.config import Settings
from crm.core.errors import ApiError
from crm.follow_ups.drafts import OUTLOOK, can_contact, fallback_method, own_mailbox
from crm.kunder import quote_templates, quotes
from crm.kunder.timeline_children import ChildEvent, Description, register_child_timeline_source
from crm.mail import drafts as mail_drafts
from crm.mail import preferences
from crm.mail.provider import Address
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
        OUTLOOK if account else fallback_method(preference, address, subject, rendered.body_text)
    )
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
        ),
    )
    await log_audit(
        conn,
        ctx,
        "quote.draft_prepared",
        target=(quotes.ENTITY, quote_id),
        metadata={"draft_id": str(row["id"]), "open_method": method},
    )
    plan = _Plan(dict(row), account, reconnect, missing)
    if account is not None:
        plan.to, plan.cc = await mail_drafts.recipients(conn, ctx, row)
    return plan


async def prepare_quote_draft(
    ctx: OrgContext, settings: Settings, quote_id: UUID, *, open_anyway: bool = False
) -> dict[str, Any]:
    """Prepare the quote's draft and say how to open it (see the module docstring)."""
    fallback_only = False
    while True:
        # A short transaction; the provider is called after its commit, never inside it.
        async with org_tx(ctx) as conn:
            plan = await _plan(
                conn, ctx, settings, quote_id, open_anyway=open_anyway, fallback_only=fallback_only
            )
        row = plan.row
        if plan.account is not None:
            try:
                row = await mail_drafts.create_in_mailbox(
                    ctx, settings, row, plan.to, plan.cc, retry=False
                )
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
        }


# --- the quote's Historik ----------------------------------------------------------------------


async def _describe_draft(conn: Connection, event: ChildEvent) -> Description | None:
    # Only a draft that exists: one that is still being created or failed is not shown.
    if event.action != "created" or event.child.get("status") in ("pending", "failed"):
        return None
    return Description(
        "kunder.child.quoteDraftPrepared", {"open_method": event.child.get("open_method")}
    )


register_child_timeline_source("email_draft", "quote", "quote_id", _describe_draft)
