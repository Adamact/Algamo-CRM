"""**Öppna utkast** for one follow-up (#92): a ready, personalised email in the member's
own mail client, preferably as a reply in the original thread. The CRM never sends (R1,
R8): it prepares a draft that the person reads, adjusts and sends; send detection (#89)
then closes the follow-up and schedules the next attempt. One contact at a time (R9).

    answer = await open_follow_up_draft(ctx, settings, follow_up_id, open_anyway=False)

1. The follow-up must be this organization's (404), open (409 `follow_up_state`), have a
   contact (its own, or a deal's primary contact; 422 `no_contact`) that may be contacted
   (409 `do_not_contact`, `can_contact`) and has an address (422 `no_email`). A quote's
   expiry reminder (#121) writes only to the quote's Kontaktperson (422 `choose_recipient`
   without one, `contact_deleted` when it is in the Papperskorg) with the template
   "Påminnelse om offert" (crm.kunder.quote_templates).
2. The template is `pick_follow_up_template` (crm.follow_ups.templates), rendered with
   MAIL's renderer. Variables without a value are `missing`; unless `open_anyway`, that
   is a 409 `missing_values` and nothing is prepared ("Saknar värde: … Öppna ändå?").
3. Work on a follow-up is serialized (`pg_advisory_xact_lock` while the draft row is
   claimed), so a double click prepares one draft: the second call finds the first one's
   row and waits for its outcome instead of creating another.
4. Reuse: the latest draft row of this follow-up and member. An Outlook draft in the
   member's current mailbox that the provider still calls a draft is opened again; once
   it is gone (404) a new one is made, and one the member already sent is recorded as
   sent (`follow_up_state`, the follow-up is done). A fallback row of the last hour is
   answered again. Another member's drafts are never reused.
5. A new draft goes through MAIL (`crm.mail.drafts.prepare` and `create_in_mailbox`), so
   the row, the history, the audit entry, idempotency and send detection are MAIL's. The
   way it opens is the member's **Öppna utkast i** preference: Outlook needs a connected
   mailbox linked here. If the follow-up's trigger message is in that mailbox, the draft
   is a reply in its thread (`create_reply_draft`); otherwise a new draft with the
   template's subject. Without a mailbox: the `mailto:` link when it fits, else the .eml
   file, and the copyable text either way. An expired or revoked sign-in falls back the
   same way with `reconnect: true` ("Din Outlook-anslutning har gått ut. …"). A member
   whose mailbox here is an IMAP one (#126) gets the draft in its Drafts folder
   (`imap_draft`, never a reply thread); a created one is answered again as it is.

The answer is MAIL's `drafts.result` (the compose dialog's shape) plus `reused`,
`missing` and `reconnect`. Each draft row with a `follow_up_id` is the timeline's
`draft_opened` entry (crm.follow_ups.timeline); "skickade" only comes with a send.
"""

import asyncio
import time
import uuid
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any, Literal
from uuid import UUID

import httpx

from crm.core import clock
from crm.core.config import Settings
from crm.core.errors import ApiError
from crm.follow_ups.settings import get_follow_up_settings
from crm.follow_ups.templates import (
    builtin_template,
    pick_follow_up_template,
    template_language,
)
from crm.kunder import quote_templates
from crm.kunder.quote_templates import pick_quote_template
from crm.mail import drafts as mail_drafts
from crm.mail import preferences, send_detection, tokens
from crm.mail.graph import client as graph_client
from crm.mail.graph.client import GraphError
from crm.mail.mailto import build_mailto
from crm.mail.outreach_hooks import after_commit
from crm.mail.provider import Address, CreatedDraft, ProviderContext
from crm.mail.registry import get_mail_provider
from crm.mail.repo import reply_target
from crm.mail.templates import render_template
from crm.mail.templates.render import Rendered
from crm.mail.templates.repo import last_outreach, organization_values
from crm.mail.templates.variables import TemplateValues
from crm.tenant.context import OrgContext
from crm.tenant.tx import Connection, org_tx

Row = dict[str, Any]
QUOTE_REMINDER = "quote_expiry"

# A pending Outlook row younger than this is another call's draft in the making. It covers
# the slowest create the Graph client allows: a reply is up to three requests (createReply,
# reading the quoted body, PATCH), each with its timeouts and Retry-After waits, plus the
# token refresh. Younger than this, a second call waits instead of creating a second draft.
_SLOWEST_GRAPH_REQUEST = (
    graph_client.MAX_ATTEMPTS * graph_client.TIMEOUT_SECONDS
    + (graph_client.MAX_ATTEMPTS - 1) * graph_client.MAX_RETRY_AFTER_SECONDS
)
IN_FLIGHT = timedelta(seconds=3 * _SLOWEST_GRAPH_REQUEST + 30)
# How long a second call waits for the first one's outcome before giving up (409
# `draft_in_progress`), and how often it looks.
WAIT_SECONDS = 20.0
POLL_SECONDS = 0.25
# A fallback (mailto, .eml, text) prepared this recently is answered again.
FALLBACK_REUSE = timedelta(hours=1)
OUTLOOK = "outlook_web"
# A draft in the member's IMAP Drafts folder (#126): no link, opened in their mail program.
IMAP = "imap_draft"
SERVER_METHODS = (OUTLOOK, IMAP)


# --- who the email is for -------------------------------------------------------------------


@dataclass(frozen=True)
class Target:
    follow_up: Row
    contact: Row
    email: str
    deal: Row | None
    # A quote's expiry reminder (#121): the quote it reminds about.
    quote: Row | None = None


def can_contact(contact: Row) -> bool:
    """Whether the contact may be contacted at all. Today "Kontakta inte" (#111); the
    consent rules of #112 replace this one helper."""
    return not contact["do_not_contact"]


async def _lock(conn: Connection, org_id: UUID, follow_up_id: UUID) -> None:
    await conn.execute(
        "select pg_advisory_xact_lock(hashtextextended(%s, 0))",
        (f"follow_up_draft:{org_id}:{follow_up_id}",),
    )


async def load_target(conn: Connection, ctx: OrgContext, follow_up_id: UUID) -> Target:
    cur = await conn.execute(
        "select * from follow_ups where organization_id = %s and id = %s and deleted_at is null",
        (ctx.org.id, follow_up_id),
    )
    follow_up = await cur.fetchone()
    if follow_up is None:
        raise ApiError(404, "not_found")
    if follow_up["status"] != "open":
        raise ApiError(409, "follow_up_state", details={"status": follow_up["status"]})
    deal = None
    if follow_up["deal_id"] is not None:
        cur = await conn.execute(
            "select id, name, primary_contact_id from deals"
            " where organization_id = %s and id = %s and deleted_at is null",
            (ctx.org.id, follow_up["deal_id"]),
        )
        deal = await cur.fetchone()
    quote = None
    if follow_up["kind"] == QUOTE_REMINDER:
        # Only to the quote's own Kontaktperson (#121): without one the member chooses the
        # recipient ("Välj mottagare") on the quote.
        cur = await conn.execute(
            "select * from quotes where organization_id = %s and id = %s and deleted_at is null",
            (ctx.org.id, follow_up["quote_id"]),
        )
        quote = await cur.fetchone()
        if quote is None:
            raise ApiError(404, "not_found")
        contact_id = follow_up["contact_id"]
        if contact_id is None:
            raise ApiError(422, "choose_recipient")
    else:
        contact_id = follow_up["contact_id"] or (deal["primary_contact_id"] if deal else None)
    if contact_id is None:
        raise ApiError(422, "no_contact")
    cur = await conn.execute(
        "select p.id, p.first_name, p.last_name, p.job_title, p.company_id,"
        " p.preferred_language, p.do_not_contact, c.name as company_name"
        " from people p left join companies c on c.organization_id = p.organization_id"
        " and c.id = p.company_id and c.deleted_at is null"
        " where p.organization_id = %s and p.id = %s and p.deleted_at is null",
        (ctx.org.id, contact_id),
    )
    contact = await cur.fetchone()
    if contact is None:
        raise ApiError(422, "contact_deleted" if quote is not None else "no_contact")
    if not can_contact(contact):
        raise ApiError(409, "do_not_contact")
    cur = await conn.execute(
        "select email from person_emails where organization_id = %s and person_id = %s"
        " and deleted_at is null order by is_primary desc, created_at, id limit 1",
        (ctx.org.id, contact_id),
    )
    email = await cur.fetchone()
    if email is None:
        raise ApiError(422, "no_email")
    return Target(
        dict(follow_up),
        dict(contact),
        email["email"],
        dict(deal) if deal else None,
        dict(quote) if quote else None,
    )


# --- what it says ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Text:
    template_id: UUID | None
    language: str
    rendered: Rendered


async def render_for(
    conn: Connection, ctx: OrgContext, target: Target, template_id: UUID | None
) -> Text:
    """The follow-up's email: the given template (this organization's, else 404), else the
    follow-up's own (a website lead's "Svar på demoförfrågan", #123) while it is live, else
    the picked one, or the built-in text when the organization has no follow-up default."""
    follow_up, contact = target.follow_up, target.contact
    attempt = follow_up["attempt_number"]
    if target.quote is not None and template_id is None:
        return await _render_quote_reminder(conn, ctx, target)

    async def live_template(wanted: UUID) -> Any:
        cur = await conn.execute(
            "select * from email_templates where organization_id = %s and id = %s"
            " and deleted_at is null",
            (ctx.org.id, wanted),
        )
        return await cur.fetchone()

    if template_id is not None:
        template = await live_template(template_id)
        if template is None:
            raise ApiError(404, "not_found")
    else:
        own = follow_up.get("template_id")
        template = await live_template(own) if own is not None else None
        if template is None:
            template = await pick_follow_up_template(
                conn,
                ctx.org.id,
                attempt,
                contact["preferred_language"],
                org_default_language=ctx.org.default_locale,
            )
    if template is not None:
        subject, body, language = template["subject"], template["body"], template["language"]
        chosen: UUID | None = template["id"]
    else:
        rules = (await get_follow_up_settings(conn, ctx.org.id)).rules
        language = template_language(contact["preferred_language"], ctx.org.default_locale)[0]
        builtin = builtin_template(attempt, rules.max_attempts, language)
        subject, body, chosen = builtin.subject, builtin.body, None
    outreach = await last_outreach(conn, ctx, contact["id"], follow_up["trigger_event_id"])
    if not outreach and follow_up["trigger_event_id"] is not None:
        outreach = await last_outreach(conn, ctx, contact["id"])
    values = TemplateValues(
        contact={k: contact[k] for k in ("first_name", "last_name", "job_title")},
        company={"name": contact["company_name"]} if contact["company_name"] else None,
        deal={"name": target.deal["name"]} if target.deal else None,
        sender={"name": ctx.user.display_name},
        organization=await organization_values(conn, ctx),
        extra={"language": language, "attempt": attempt, **outreach},
    )
    return Text(chosen, language, render_template(subject, body, values))


async def _render_quote_reminder(conn: Connection, ctx: OrgContext, target: Target) -> Text:
    """A quote's expiry reminder (#121): the template "Påminnelse om offert"."""
    contact, quote = target.contact, target.quote
    assert quote is not None  # noqa: S101 - only called for a quote's reminder
    template, language = await pick_quote_template(
        conn, ctx.org.id, quote_templates.REMINDER, contact["preferred_language"],
        ctx.org.default_locale,
    )  # fmt: skip
    if template is not None:
        subject, body, chosen = template["subject"], template["body"], template["id"]
    else:
        builtin = quote_templates.builtin_template(quote_templates.REMINDER, language)
        subject, body, chosen = builtin.subject, builtin.body, None
    values = TemplateValues(
        contact={k: contact[k] for k in ("first_name", "last_name", "job_title")},
        company={"name": contact["company_name"]} if contact["company_name"] else None,
        deal={"name": target.deal["name"]} if target.deal else None,
        sender={"name": ctx.user.display_name},
        organization={"name": ctx.org.name},
        extra={"language": language, "quote": quote_templates.quote_values(quote)},
    )
    return Text(chosen, language, render_template(subject, body, values))


def fallback_subject(target: Target, language: str, attempt: int | None, max_attempts: int) -> str:
    """The subject when the template's came out empty."""
    if target.quote is not None:
        return quote_templates.builtin_template(quote_templates.REMINDER, language).subject
    return builtin_template(attempt, max_attempts, language).subject


# --- the member's mailbox -------------------------------------------------------------------


async def own_mailbox(conn: Connection, ctx: OrgContext) -> Row | None:
    """The caller's own mailbox with an active link here (any account status): Outlook,
    else an IMAP mailbox (#126), whose drafts go to its Drafts folder."""
    cur = await conn.execute(
        "select a.id, a.status, a.provider from mail_account_org_links l join mail_accounts a"
        " on a.id = l.mail_account_id"
        " where l.organization_id = %s and l.user_id = %s and l.status = 'active'"
        " and l.deleted_at is null and a.user_id = %s and a.provider in ('microsoft', 'imap')"
        " and a.deleted_at is null order by a.provider = 'microsoft' desc, l.created_at limit 1",
        (ctx.org.id, ctx.user.id, ctx.user.id),
    )
    return await cur.fetchone()


def server_method(mailbox: Row) -> str:
    """How a draft in this mailbox opens: Outlook on the web, or the IMAP Drafts folder."""
    return IMAP if mailbox["provider"] == "imap" else OUTLOOK


async def trigger_message(
    conn: Connection, ctx: OrgContext, follow_up: Row, mail_account_id: UUID
) -> str | None:
    """The provider id of the message that started the follow-up, when it is in this
    mailbox of the caller's: the stored message's copy there, or the CRM draft that was
    sent from it (its immutable id follows the message into Sent Items)."""
    if follow_up["trigger_event_id"] is None:
        return None
    return await reply_target.own_provider_message_id(
        conn,
        org_id=ctx.org.id,
        user_id=ctx.user.id,
        event_id=follow_up["trigger_event_id"],
        mail_account_id=mail_account_id,
    )


# --- one pass under the lock ----------------------------------------------------------------


@dataclass
class Plan:
    """What one locked pass decided; the provider calls happen after its commit.

    - `wait`: another call is creating this follow-up's draft right now;
    - `check`: ask the provider whether the member's Outlook draft is still a draft;
    - `create`: create (or, with `retry`, look up first) the Outlook draft of `row`;
    - `answer`: `row` is ready (a fallback)."""

    action: Literal["wait", "check", "create", "answer"]
    row: Row | None = None
    reply_to: str | None = None
    retry: bool = False
    reused: bool = False
    reconnect: bool = False
    missing: list[str] = field(default_factory=list)
    to: list[Address] = field(default_factory=list)
    cc: list[Address] = field(default_factory=list)


async def _candidate(
    conn: Connection, ctx: OrgContext, follow_up_id: UUID, skip: set[UUID]
) -> Row | None:
    """The member's latest draft row of the follow-up that may still be in use."""
    cur = await conn.execute(
        "select d.*, (d.status = 'pending' and d.created_at > now() - %s) as in_flight,"
        " d.created_at > now() - %s as recent"
        " from email_drafts d where d.organization_id = %s and d.follow_up_id = %s"
        " and d.user_id = %s and d.deleted_at is null"
        " and d.status in ('pending', 'unknown', 'created') and not (d.id = any(%s))"
        " and d.status_reason is distinct from 'not_found'"
        " order by d.created_at desc, d.id desc limit 1",
        (IN_FLIGHT, FALLBACK_REUSE, ctx.org.id, follow_up_id, ctx.user.id, list(skip)),
    )
    return await cur.fetchone()


def fallback_method(preference: str, to: str, subject: str, body: str) -> str:
    """`gmail` when the member chose it (#124: a compose window, whatever the length);
    `eml` when the member chose it or the text is too long for a `mailto:` link."""
    if preference == mail_drafts.GMAIL:
        return mail_drafts.GMAIL
    if preference == "eml" or build_mailto([to], [], subject, body) is None:
        return "eml"
    return "mailto"


async def _plan(
    conn: Connection,
    ctx: OrgContext,
    settings: Settings,
    follow_up_id: UUID,
    *,
    open_anyway: bool,
    template_id: UUID | None,
    skip: set[UUID],
    fallback_only: bool,
) -> Plan:
    target = await load_target(conn, ctx, follow_up_id)
    mailbox = await own_mailbox(conn, ctx)
    preference = await preferences.default_open_method(conn, ctx.org.id, ctx.user.id)
    wants_outlook = preference == OUTLOOK and mailbox is not None
    # A mailbox whose sign-in expired: the fallback, with "Anslut igen".
    reconnect = fallback_only or (wants_outlook and mailbox["status"] != "active")
    account = mailbox["id"] if wants_outlook and not reconnect else None

    candidate = await _candidate(conn, ctx, follow_up_id, skip)
    imap = mailbox is not None and mailbox["provider"] == "imap"
    if candidate is not None and candidate["open_method"] in SERVER_METHODS:
        if candidate["in_flight"]:
            return Plan("wait")
        if account is not None and candidate["mail_account_id"] == account:
            if candidate["status"] == "created" and candidate["provider_message_id"]:
                if candidate["open_method"] == IMAP:
                    # Still in the Drafts folder as far as the CRM knows: the same answer
                    # (the poll marks it sent once it shows up in Skickat).
                    return Plan("answer", row=candidate, reused=True)
                return Plan("check", row=candidate)
            # An earlier call broke off (timeout, crash): MAIL looks the draft up first.
            to, cc = await mail_drafts.recipients(conn, ctx, candidate)
            reply_to = None if imap else await trigger_message(conn, ctx, target.follow_up, account)
            return Plan(
                "create", row=candidate, reply_to=reply_to, retry=True, reused=True, to=to, cc=cc
            )
    elif candidate is not None and candidate["recent"] and account is None:
        return Plan("answer", row=candidate, reused=True, reconnect=reconnect)

    text = await render_for(conn, ctx, target, template_id)
    missing = list(text.rendered.missing)
    if missing and not open_anyway:
        raise ApiError(409, "missing_values", details={"missing": missing})
    subject = text.rendered.subject[: mail_drafts.SUBJECT_LIMIT].strip()
    if not subject:  # e.g. a subject of only variables without values, opened anyway
        rules = (await get_follow_up_settings(conn, ctx.org.id)).rules
        attempt = target.follow_up["attempt_number"]
        subject = fallback_subject(target, text.language, attempt, rules.max_attempts)
    body = text.rendered.body_text
    method = (
        server_method(mailbox)
        if account and mailbox is not None
        else fallback_method(preference, target.email, subject, body)
    )
    request = mail_drafts.DraftRequest(
        draft_id=uuid.uuid4(),
        contact_id=target.contact["id"],
        to=(target.email,),
        cc=(),
        subject=subject,
        body_text=body,
        open_method=method,
        template_id=text.template_id,
        deal_id=target.follow_up["deal_id"],
        follow_up_id=follow_up_id,
        quote_id=target.quote["id"] if target.quote else None,
    )
    row, _made = await mail_drafts.prepare(conn, ctx, settings, request)
    if account is None:
        return Plan("answer", row=row, missing=missing, reconnect=reconnect)
    to, cc = await mail_drafts.recipients(conn, ctx, row)
    reply_to = None if imap else await trigger_message(conn, ctx, target.follow_up, account)
    return Plan("create", row=row, reply_to=reply_to, missing=missing, to=to, cc=cc)


# --- after the commit: the provider ---------------------------------------------------------


async def _status(ctx: OrgContext, settings: Settings, row: Row) -> str:
    """`draft`, `sent` or `not_found`; `draft` when the provider cannot tell right now
    (opening the link again is harmless). Raises MailReauthRequired."""
    provider = get_mail_provider("microsoft", settings)
    try:
        token = await tokens.get_valid_access_token(
            ctx.db, settings, provider, ctx.user.id, row["mail_account_id"]
        )
        return await provider.get_draft_status(
            ProviderContext(str(row["mail_account_id"]), token),
            CreatedDraft(provider_message_id=row["provider_message_id"]),
        )
    except (GraphError, httpx.HTTPError, tokens.MailTokenUnavailable):
        return "draft"


async def _record_sent(ctx: OrgContext, row: Row) -> None:
    """The member already sent the draft: record it as send detection would (#81), which
    fulfils the follow-up (#89)."""
    async with after_commit(), org_tx(ctx) as conn:
        cur = await conn.execute(
            "select * from email_drafts where organization_id = %s and id = %s for update",
            (ctx.org.id, row["id"]),
        )
        current = await cur.fetchone()
        if current is not None and current["status"] == "created":
            await send_detection.mark_draft_sent(
                conn,
                ctx.org.id,
                current,
                sent_at=clock.now(),
                match_method="immutable_id",
                source="graph",
                actor_user_id=ctx.user.id,
                external_ref=current["internet_message_id"],
                thread_key=current["conversation_id"],
            )


async def _mark_not_found(ctx: OrgContext, row: Row) -> None:
    """Noted as send detection notes it; the lifecycle job decides later (#81)."""
    async with org_tx(ctx) as conn:
        await conn.execute(
            "update email_drafts set status_reason = 'not_found', updated_by_user_id = %s"
            " where organization_id = %s and id = %s and status = 'created'",
            (ctx.user.id, ctx.org.id, row["id"]),
        )


def _answer(
    ctx: OrgContext, row: Row, *, reused: bool, missing: list[str], reconnect: bool
) -> dict[str, Any]:
    return {
        **mail_drafts.result(ctx, row),
        "reused": reused,
        "missing": missing,
        "reconnect": reconnect,
    }


async def open_follow_up_draft(
    ctx: OrgContext,
    settings: Settings,
    follow_up_id: UUID,
    *,
    open_anyway: bool = False,
    template_id: UUID | None = None,
) -> dict[str, Any]:
    """Prepare (or reopen) the follow-up's draft; see the module docstring."""
    skip: set[UUID] = set()
    fallback_only = False
    deadline = time.monotonic() + WAIT_SECONDS
    while True:
        # Short transactions only: the lock is held while a row is claimed, never during
        # a provider call (the API role's idle-in-transaction timeout).
        async with org_tx(ctx) as conn:
            await _lock(conn, ctx.org.id, follow_up_id)
            plan = await _plan(
                conn,
                ctx,
                settings,
                follow_up_id,
                open_anyway=open_anyway,
                template_id=template_id,
                skip=skip,
                fallback_only=fallback_only,
            )
        if plan.action == "wait":
            if time.monotonic() > deadline:
                raise ApiError(409, "draft_in_progress")
            await asyncio.sleep(POLL_SECONDS)
            continue
        row = plan.row
        assert row is not None  # noqa: S101 - every other action names its row
        if plan.action == "answer":
            return _answer(
                ctx, row, reused=plan.reused, missing=plan.missing, reconnect=plan.reconnect
            )
        if plan.action == "check":
            try:
                status = await _status(ctx, settings, row)
            except tokens.MailReauthRequired:
                fallback_only = True
                continue
            if status == "draft":
                return _answer(ctx, row, reused=True, missing=[], reconnect=False)
            if status == "sent":
                await _record_sent(ctx, row)
                raise ApiError(409, "follow_up_state", details={"status": "done"})
            # Deleted in Outlook (404): a new draft.
            await _mark_not_found(ctx, row)
            skip.add(row["id"])
            continue
        try:
            row = await mail_drafts.create_in_mailbox(
                ctx, settings, row, plan.to, plan.cc, retry=plan.retry, reply_to=plan.reply_to
            )
        except ApiError as error:
            if error.code != "reauth":
                raise
            # The sign-in expired or was revoked (MAIL marked the row failed): fall back.
            fallback_only = True
            continue
        return _answer(ctx, row, reused=plan.reused, missing=plan.missing, reconnect=False)
