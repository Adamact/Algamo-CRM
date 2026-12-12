"""Processing an inbound form submission into a lead (#123): the `process_inbound_submission`
job's work, in one transaction per submission.

1. **Företag:** matched by organisationsnummer (10 digits, #34), then by the e-mail's domain
   (never a free-mail domain), then by name (`normalize_company_name`: case, accents and
   Unicode form, "AB"/"Aktiebolag" ignored). A soft-deleted match is restored, not
   duplicated. Otherwise it is created from `company`; without one, a free-mail sender gets
   "<Namn> (företag saknas)" and the follow-up also says "Komplettera företagsuppgifter".
   "Källa" (`lead_source`) maps 1:1 from the website's value, unknown values to "Annat".
2. **Kontaktperson:** matched by e-mail address (primary or not, case-insensitive; a
   soft-deleted match is restored), else created with `name` split at its last space.
3. **Affär:** "Demo - <Företag>" (an en dash) in the endpoint's pipeline and stage, owned by the
   endpoint's Ansvarig. If the person already has an open deal, no deal is created: the
   note goes there and the submission is `updated`.
4. **Anteckning** on the deal, person and company: the message, invoices per month, page,
   UTM data, source and the consent text version.
5. **Uppföljning** "Svara på demoförfrågan", due by the end of the next working day
   (`crm.inbound.due`), with the template "Svar på demoförfrågan" when the organization has
   one. The user opens the draft and sends it from their own mail client (R1): nothing
   here sends e-mail.

Everything is written through the KUN services in an `integration_tx` whose source is
`inbound_form:<endpoint id>`, so the history names "Webbformulär: <endpoint name>". An
error rolls the transaction back and marks the submission `failed` with its reason.
"""

import logging
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from uuid import UUID

from crm.auth.permissions import PERMISSIONS
from crm.calendar.dates import to_org_local_date
from crm.core import clock
from crm.core.config import get_settings
from crm.core.db import Database
from crm.core.errors import ApiError
from crm.domain.company_name import normalize_company_name
from crm.domain.free_mail_domains import is_free_mail_domain
from crm.domain.org_number import normalize_org_number
from crm.follow_ups import actions as follow_up_actions
from crm.follow_ups.engine import org_calendar_at
from crm.gdpr.suppression import is_suppressed
from crm.inbound.due import reply_due_date
from crm.inbound.endpoints import lead_owner
from crm.inbound.payload import InboundPayload
from crm.inbound.submissions import DUPLICATE_WINDOW
from crm.kunder import companies, deals, notes, people
from crm.privacy.provenance import set_provenance
from crm.tenant.tx import Connection, integration_tx, system_tx

logger = logging.getLogger("crm.inbound")

FOLLOW_UP_NOTE = "Svara på demoförfrågan"
COMPLETE_COMPANY = "Komplettera företagsuppgifter"
REPLY_TEMPLATE = "Svar på demoförfrågan"
MISSING_COMPANY = "{name} (företag saknas)"
DEAL_NAME = "Demo \u2013 {company}"  # with an en dash, as the issue writes it
NAME_LIMIT = 200


@dataclass(frozen=True)
class _Org:
    id: UUID


@dataclass(frozen=True)
class _NoUser:
    id: None = None


RESTORE_PERMISSIONS = frozenset({"records.restore_any", "records.restore_own"})


@dataclass(frozen=True)
class IntakeContext:
    """What the KUN services need from an OrgContext, for a job without a user: the
    organization, no user, every record permission (the endpoint's admin set it up) but
    restoring from the Papperskorg, and the actor type `log_audit` records. Anyone can fill
    in a public form, so a submission never undoes a member's deletion (security review
    2026-12-12)."""

    org: _Org
    user: _NoUser = field(default_factory=_NoUser)
    permissions: frozenset[str] = frozenset(PERMISSIONS) - RESTORE_PERMISSIONS
    request_id: str | None = None
    actor_type: str = "integration"


@dataclass
class Outcome:
    status: str
    error: str | None = None
    company_id: UUID | None = None
    person_id: UUID | None = None
    deal_id: UUID | None = None


def source_for(endpoint_id: UUID) -> str:
    return f"inbound_form:{endpoint_id}"


def error_reason(error: Exception) -> str:
    """A short reason for the log ("invalid_field:phone"), never a value."""
    if isinstance(error, ApiError | follow_up_actions.InvalidAction):
        field_name = (error.details or {}).get("field")
        return f"{error.code}:{field_name}" if field_name else error.code
    return "internal_error"


def split_name(name: str | None) -> tuple[str | None, str | None]:
    """At the last space: "Anna Maria Berg" -> ("Anna Maria", "Berg")."""
    text = " ".join((name or "").split())
    if not text:
        return None, None
    first, _, last = text.rpartition(" ")
    return (first, last) if first else (last, None)


def _nfc(text: str | None) -> str | None:
    cleaned = " ".join(unicodedata.normalize("NFC", text or "").split())
    return cleaned or None


def _clip(text: str, limit: int = NAME_LIMIT) -> str:
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


# --- matching ------------------------------------------------------------------------------


async def _pick(conn: Connection, query: str, params: tuple[Any, ...]) -> dict[str, Any] | None:
    """The oldest live match. A company in the Papperskorg is never matched: a public form
    must not restore what a member deleted, so a new company is created instead."""
    cur = await conn.execute(
        query + " and c.deleted_at is null order by c.created_at, c.id limit 1",
        params,
    )
    row = await cur.fetchone()
    return dict(row) if row else None


async def find_company(
    conn: Connection, org_id: UUID, payload: InboundPayload
) -> dict[str, Any] | None:
    select = "select c.id, c.name, c.org_number, c.lead_source from companies c"
    org_number = normalize_org_number(payload.org_number) if payload.org_number else None
    if org_number:
        found = await _pick(
            conn,
            select + " where c.organization_id = %s and c.org_number = %s",
            (org_id, org_number),
        )
        if found:
            return found
    domain = payload.email.rpartition("@")[2]
    if domain and not is_free_mail_domain(domain):
        found = await _pick(
            conn,
            select + " where c.organization_id = %s and lower(c.domain) = %s"
            " and (c.org_number is null or %s::text is null or c.org_number = %s)",
            (org_id, domain, org_number, org_number),
        )
        if found:
            return found
    key = normalize_company_name(_nfc(payload.company))
    if key:
        return await _pick(
            conn,
            select + " join company_name_keys k on k.company_id = c.id"
            " and k.organization_id = c.organization_id"
            " where c.organization_id = %s and k.name_key = %s"
            " and (c.org_number is null or %s::text is null or c.org_number = %s)",
            (org_id, key, org_number, org_number),
        )
    return None


async def _org_number_only_in_trash(
    conn: Connection, org_id: UUID, payload: InboundPayload
) -> bool:
    org_number = normalize_org_number(payload.org_number) if payload.org_number else None
    if not org_number:
        return False
    cur = await conn.execute(
        "select bool_and(deleted_at is not null) as all_deleted from companies"
        " where organization_id = %s and org_number = %s",
        (org_id, org_number),
    )
    row = await cur.fetchone()
    return bool(row and row["all_deleted"])


async def _lead_source_option(conn: Connection, org_id: UUID, key: str) -> dict[str, Any] | None:
    """The "Källa" option for `key`, else "Annat", else None (an organization without it)."""
    cur = await conn.execute(
        "select value, label from field_options where organization_id = %s"
        " and object_type = 'company' and field_key = 'lead_source' and value = any(%s)"
        " and is_active and deleted_at is null order by (value = %s) desc limit 1",
        (org_id, [key, "other"], key),
    )
    row = await cur.fetchone()
    return dict(row) if row else None


async def _create(create: Any, *args: Any, **kwargs: Any) -> dict[str, Any]:
    """Create through a KUN service; a likely duplicate (#42) the matching above did not
    take is acknowledged, as a member would with "Skapa ändå" (and audited the same way)."""
    try:
        return await create(*args, **kwargs)  # type: ignore[no-any-return]
    except ApiError as error:
        if error.code != "duplicate_candidates":
            raise
        candidates = (error.details or {}).get("candidates") or []
        return await create(  # type: ignore[no-any-return]
            *args, **kwargs, acknowledged_duplicate_ids=[c["id"] for c in candidates]
        )


async def _company(
    conn: Connection,
    ctx: IntakeContext,
    payload: InboundPayload,
    owner: UUID,
    source: dict[str, Any] | None,
) -> tuple[dict[str, Any], bool]:
    """`(company, incomplete)`: the matched live company, or a new one."""
    found = await find_company(conn, ctx.org.id, payload)
    if found is not None:
        if source is not None and not found["lead_source"]:
            await companies.update_company_fields(
                conn,
                ctx,
                found["id"],
                [("lead_source", None, source["value"])],  # type: ignore[arg-type]
            )
        return found, False
    domain = payload.email.rpartition("@")[2]
    free_mail = is_free_mail_domain(domain)
    name = _nfc(payload.company)
    incomplete = name is None
    if name is None:
        who = _nfc(payload.name) or payload.email
        name = MISSING_COMPANY.format(name=who) if free_mail else domain
    values: dict[str, Any] = {"name": _clip(name), "owner_user_id": owner}
    org_number = normalize_org_number(payload.org_number) if payload.org_number else None
    if org_number:
        values["org_number"] = org_number
    if not free_mail:
        values["domain"] = domain
    if source is not None:
        values["lead_source"] = source["value"]
    created = await _create(companies.create_company, conn, ctx, values)  # type: ignore[arg-type]
    return created, incomplete


async def _person(
    conn: Connection,
    ctx: IntakeContext,
    payload: InboundPayload,
    company_id: UUID,
    owner: UUID,
    endpoint_name: str,
) -> tuple[UUID, bool]:
    """`(person id, phone_saved)`: the matched live contact, or a new one. A contact in
    the Papperskorg was refused before (`_process`)."""
    found = await people.find_person_by_email(conn, ctx, payload.email)  # type: ignore[arg-type]
    if found is not None:
        person_id: UUID = found["person_id"]
        if found["deleted"]:
            raise ApiError(409, "contact_deleted")
        cur = await conn.execute(
            "select company_id from people where organization_id = %s and id = %s",
            (ctx.org.id, person_id),
        )
        row = await cur.fetchone()
        if row is not None and row["company_id"] is None:
            await people.update_person_fields(
                conn,
                ctx,
                person_id,
                [("company_id", None, company_id)],  # type: ignore[arg-type]
            )
        return person_id, False
    first, last = split_name(_nfc(payload.name))
    values: dict[str, Any] = {
        "first_name": first,
        "last_name": last,
        "company_id": company_id,
        "owner_user_id": owner,
    }
    emails = [{"email": payload.email, "is_primary": True, "label": "work"}]
    phone_saved = bool(payload.phone)
    try:
        created = await _create(
            people.create_person,
            conn,
            ctx,  # type: ignore[arg-type]
            {**values, "phone": payload.phone} if payload.phone else values,
            emails,
        )
    except ApiError as error:
        # A phone number the contact form accepted but the CRM does not: keep it in the
        # note instead of losing the lead.
        if not payload.phone or (error.details or {}).get("field") != "phone":
            raise
        created = await _create(people.create_person, conn, ctx, values, emails)  # type: ignore[arg-type]
        phone_saved = False
    await set_provenance(conn, ctx.org.id, created["id"], "web_form", endpoint_name)
    return created["id"], phone_saved


async def open_deal(conn: Connection, org_id: UUID, person_id: UUID) -> UUID | None:
    """The person's most recent open deal, if any."""
    cur = await conn.execute(
        "select d.id from deals d join pipeline_stages s"
        " on s.id = d.stage_id and s.organization_id = d.organization_id"
        " where d.organization_id = %s and d.primary_contact_id = %s"
        " and d.deleted_at is null and s.category = 'open'"
        " order by d.created_at desc, d.id limit 1",
        (org_id, person_id),
    )
    row = await cur.fetchone()
    return row["id"] if row else None


# --- the note ------------------------------------------------------------------------------


def _paragraph(text: str) -> dict[str, Any]:
    return (
        {"type": "paragraph", "content": [{"type": "text", "text": text}]}
        if text
        else {"type": "paragraph"}
    )


def note_lines(
    payload: InboundPayload,
    *,
    source_label: str | None,
    phone_saved: bool,
    incomplete: bool,
) -> list[str]:
    """ "Label: value" lines for what the records do not hold."""
    lines = []
    if payload.invoices_per_month:
        lines.append(f"Fakturor per månad: {payload.invoices_per_month}")
    if source_label:
        lines.append(f"Källa: {source_label}")
    if payload.unknown_lead_source:
        lines.append(f"Källa enligt formuläret: {payload.unknown_lead_source}")
    if payload.org_number and normalize_org_number(payload.org_number) is None:
        lines.append(f"Organisationsnummer enligt formuläret: {payload.org_number}")
    if payload.phone and not phone_saved:
        lines.append(f"Telefon: {payload.phone}")
    if payload.page_url:
        lines.append(f"Sida: {payload.page_url}")
    utm = payload.utm
    if utm and (utm.source or utm.medium or utm.campaign):
        parts = [
            f"{label} {value}"
            for label, value in (
                ("källa", utm.source),
                ("medium", utm.medium),
                ("kampanj", utm.campaign),
            )
            if value
        ]
        lines.append("UTM: " + ", ".join(parts))
    consent = payload.consent
    if consent and (consent.text_version or consent.given is not None):
        given = {True: "ja", False: "nej", None: "okänt"}[consent.given]
        version = f", textversion {consent.text_version}" if consent.text_version else ""
        lines.append(f"Samtycke: {given}{version}")
    if incomplete:
        lines.append(COMPLETE_COMPANY)
    return lines


def note_body(message: str | None, lines: list[str]) -> dict[str, Any]:
    content = [_paragraph(part.strip()) for part in (message or "").split("\n") if part.strip()]
    if lines:
        content.append(
            {
                "type": "bulletList",
                "content": [{"type": "listItem", "content": [_paragraph(line)]} for line in lines],
            }
        )
    return {"type": "doc", "content": content or [_paragraph("")]}


# --- the follow-up -------------------------------------------------------------------------


async def _follow_up(
    conn: Connection,
    org_id: UUID,
    *,
    person_id: UUID,
    deal_id: UUID,
    owner: UUID,
    submitted_at: datetime,
    incomplete: bool,
) -> None:
    now = clock.now()
    org_calendar = await org_calendar_at(conn, org_id, now)
    due = reply_due_date(org_calendar.calendar, org_calendar.timezone, submitted_at)
    # A submission processed late (a retry days later) is due today, never in the past.
    due = max(due, to_org_local_date(now, org_calendar.timezone))
    note = FOLLOW_UP_NOTE + (f"\n{COMPLETE_COMPANY}" if incomplete else "")
    result = await follow_up_actions.create_manual(
        conn,
        org_id,
        actor_user_id=None,
        contact_id=person_id,
        deal_id=deal_id,
        due_date=due,
        owner_user_id=owner,
        note=note,
    )
    cur = await conn.execute(
        "select id from email_templates where organization_id = %s and name = %s"
        " and deleted_at is null order by (language = 'sv') desc, created_at limit 1",
        (org_id, REPLY_TEMPLATE),
    )
    template = await cur.fetchone()
    if template is not None:
        await conn.execute(
            "update follow_ups set template_id = %s where organization_id = %s and id = %s",
            (template["id"], org_id, result.follow_up["id"]),
        )


# --- the job -------------------------------------------------------------------------------


async def _is_duplicate(
    conn: Connection, org_id: UUID, submission: dict[str, Any], payload: InboundPayload
) -> bool:
    """The same address and message from this endpoint within DUPLICATE_WINDOW, already
    processed: a website that posted twice with two ids."""
    cur = await conn.execute(
        "select 1 from inbound_submissions where organization_id = %s and endpoint_id = %s"
        " and id <> %s and status in ('created', 'updated')"
        " and received_at between %s and %s"
        " and payload ->> 'email' = %s"
        " and coalesce(payload ->> 'message', '') = %s limit 1",
        (
            org_id,
            submission["endpoint_id"],
            submission["id"],
            submission["received_at"] - DUPLICATE_WINDOW,
            submission["received_at"],
            payload.email,
            payload.message or "",
        ),
    )
    return await cur.fetchone() is not None


async def _process(conn: Connection, org_id: UUID, submission_id: UUID) -> Outcome | None:
    cur = await conn.execute(
        "select s.*, e.name as endpoint_name, e.target_pipeline_id, e.target_stage_id,"
        " e.default_owner_user_id"
        " from inbound_submissions s join inbound_endpoints e"
        " on e.id = s.endpoint_id and e.organization_id = s.organization_id"
        " where s.organization_id = %s and s.id = %s for update of s",
        (org_id, submission_id),
    )
    row = await cur.fetchone()
    if row is None or row["status"] != "received" or row["payload"] is None:
        return None
    submission = dict(row)
    payload = InboundPayload.model_validate(submission["payload"])
    if await is_suppressed(conn, get_settings(), org_id, payload.email):
        return Outcome("rejected", "email_suppressed")
    if await _is_duplicate(conn, org_id, submission, payload):
        return Outcome("duplicate")
    owner = await lead_owner(conn, org_id, submission)
    if owner is None:
        raise ApiError(409, "no_lead_owner")
    ctx = IntakeContext(_Org(org_id))
    # The address belongs to a contact in the Papperskorg (it stays reserved for a
    # restore, #42). A public form never restores it: the submission waits, with its
    # data, until a member restores the contact and presses "Försök igen", or not.
    trashed = await people.find_person_by_email(conn, ctx, payload.email)  # type: ignore[arg-type]
    if trashed is not None and trashed["deleted"]:
        return Outcome("rejected", "contact_deleted")
    # Likewise an organisationsnummer that only a company in the Papperskorg has (#34).
    # A company matched only by domain or name in the Papperskorg is not reserved: a new
    # one is created.
    if await _org_number_only_in_trash(conn, org_id, payload):
        return Outcome("rejected", "company_deleted")
    source = await _lead_source_option(conn, org_id, payload.lead_source_key)
    company, incomplete = await _company(conn, ctx, payload, owner, source)
    person_id, phone_saved = await _person(
        conn, ctx, payload, company["id"], owner, submission["endpoint_name"]
    )
    deal_id = await open_deal(conn, org_id, person_id)
    status = "updated" if deal_id is not None else "created"
    if deal_id is None:
        deal = await deals.create_deal(
            conn,
            ctx,  # type: ignore[arg-type]
            {
                "name": _clip(DEAL_NAME.format(company=company["name"])),
                "pipeline_id": submission["target_pipeline_id"],
                "stage_id": submission["target_stage_id"],
                "company_id": company["id"],
                "primary_contact_id": person_id,
                "owner_user_id": owner,
            },
        )
        deal_id = deal["id"]
    lines = note_lines(
        payload,
        source_label=source["label"] if source else None,
        phone_saved=phone_saved,
        incomplete=incomplete,
    )
    await notes.create_note(
        conn,
        ctx,  # type: ignore[arg-type]
        title=_clip(f"Webbformulär: {submission['endpoint_name']}"),
        body=note_body(payload.message, lines),
        links=[("deal", deal_id), ("person", person_id), ("company", company["id"])],
    )
    await _follow_up(
        conn,
        org_id,
        person_id=person_id,
        deal_id=deal_id,
        owner=owner,
        submitted_at=payload.submitted_at or submission["received_at"],
        incomplete=incomplete,
    )
    return Outcome(status, None, company["id"], person_id, deal_id)


async def _finish(conn: Connection, org_id: UUID, submission_id: UUID, outcome: Outcome) -> None:
    # An erased person's address (#116): nothing of the submission is kept, not even for
    # the 90 days of the other payloads; the row stays as the delivery log.
    erased = outcome.error == "email_suppressed"
    await conn.execute(
        "update inbound_submissions set status = %s, error = %s, processed_at = now(),"
        " created_company_id = %s, created_person_id = %s, created_deal_id = %s,"
        " payload = case when %s then null else payload end"
        " where organization_id = %s and id = %s",
        (
            outcome.status,
            outcome.error,
            outcome.company_id,
            outcome.person_id,
            outcome.deal_id,
            erased,
            org_id,
            submission_id,
        ),
    )


async def process_submission(db: Database, org_id: UUID, submission_id: UUID) -> str:
    """Process one `received` submission; returns its new status ("skipped" when it is not
    waiting, e.g. a job that ran twice)."""
    async with system_tx(db, org_id) as conn:
        cur = await conn.execute(
            "select endpoint_id from inbound_submissions where organization_id = %s and id = %s",
            (org_id, submission_id),
        )
        row = await cur.fetchone()
    if row is None:
        return "skipped"
    try:
        async with integration_tx(db, org_id, source=source_for(row["endpoint_id"])) as conn:
            outcome = await _process(conn, org_id, submission_id)
            if outcome is None:
                return "skipped"
            await _finish(conn, org_id, submission_id, outcome)
            return outcome.status
    except Exception as error:
        reason = error_reason(error)
        if not isinstance(error, ApiError | follow_up_actions.InvalidAction):
            logger.exception(
                "inbound submission failed", extra={"submission_id": str(submission_id)}
            )
        else:
            logger.warning(
                "inbound submission failed",
                extra={"submission_id": str(submission_id), "reason": reason},
            )
        async with system_tx(db, org_id) as conn:
            await conn.execute(
                "update inbound_submissions set status = 'failed', error = %s,"
                " processed_at = now() where organization_id = %s and id = %s"
                " and status = 'received'",
                (reason, org_id, submission_id),
            )
        return "failed"
