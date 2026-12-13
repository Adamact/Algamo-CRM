"""The register extract (GDPR art. 15, #115): everything this organization holds about one
person, as a zip built in memory (nothing is written to disk on the server).

    archive, counts = await export_contact(conn, ctx, contact_id)
    archive, counts = await export_user(conn, ctx, user_id)
    archive, counts = await export_email(conn, ctx, "anna@exempel.test")

Run in one org-scoped read transaction: the extract is consistent and RLS-scoped, so it
never contains another organization's data (each organization is its own controller).
`counts` (rows per category) goes to the audit log; never the content.

Contact: kontakt.json, historik.json, relationer.json, epost.json, utkast.json,
utskick.json (the contact's emails in batches, #144), uppfoljning.json, moten.json (synced
meetings the contact took part in, #127), nyhetsbrev.json (newsletter consents with their
proof and the marketing suppressions of the contact's addresses, #138) and
sammanfattning.html. Member (user): profil.json,
medlemskap.json, poster.json, granskningslogg.json (action and time only), postlada.json.
Never password, session or token hashes. An address that is only a synced e-mail
participant: epost.json and nyhetsbrev.json.
"""

import html
import io
import json
import zipfile
from collections.abc import Mapping, Sequence
from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from crm.core.config import get_settings
from crm.core.errors import ApiError
from crm.gdpr.email_hash import SuppressionKeyMissing, normalize_email, unicode_email
from crm.newsletter.eligibility import hashes_of
from crm.privacy.settings import privacy_settings
from crm.tenant.context import OrgContext
from crm.tenant.tx import Connection

Archive = bytes
Counts = dict[str, int]

LEGAL_BASIS_SV = {
    "legitimate_interest": "Berättigat intresse",
    "contract": "Avtal",
    "consent": "Samtycke",
    "legal_obligation": "Rättslig förpliktelse",
    "other": "Annan",
}
DATA_SOURCE_SV = {
    "manual": "Manuellt inlagd",
    "import": "Import",
    "email": "E-post",
    "web_form": "Webbformulär",
    "referral": "Rekommendation",
    "event": "Evenemang",
    "other": "Annan",
}


def _plain(value: Any) -> Any:
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, Mapping):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_plain(v) for v in value]
    return value


def _rows(rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    return [_plain(dict(row)) for row in rows]


def _zip(files: Mapping[str, Any]) -> Archive:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in files.items():
            data = (
                content
                if isinstance(content, str)
                else json.dumps(_plain(content), ensure_ascii=False, indent=2)
            )
            archive.writestr(name, data)
    return buffer.getvalue()


async def _all(conn: Connection, query: str, params: Sequence[Any]) -> list[dict[str, Any]]:
    cur = await conn.execute(query, params)
    return _rows(await cur.fetchall())


# --- e-mail -----------------------------------------------------------------------------


async def _messages(
    conn: Connection, ctx: OrgContext, contact_id: UUID | None, addresses: Sequence[str]
) -> list[dict[str, Any]]:
    """Synced messages where the subject is a participant (by contact or by address)."""
    messages = await _all(
        conn,
        "select m.id, m.direction, m.sent_at, m.received_at, m.from_address, m.from_name,"
        " m.subject, m.body_text, m.deleted_at from email_messages m"
        " where m.organization_id = %s and exists (select 1 from email_participants p"
        " where p.organization_id = m.organization_id and p.email_message_id = m.id"
        " and (p.contact_id = %s or lower(p.address) = any(%s)))"
        " order by coalesce(m.sent_at, m.received_at), m.id",
        (ctx.org.id, contact_id, list(addresses)),
    )
    if not messages:
        return []
    participants = await _all(
        conn,
        "select email_message_id, role, address, display_name from email_participants"
        " where organization_id = %s and email_message_id = any(%s::uuid[])"
        " order by role, address",
        (ctx.org.id, [m["id"] for m in messages]),
    )
    by_message: dict[str, list[dict[str, Any]]] = {}
    for p in participants:
        by_message.setdefault(p.pop("email_message_id"), []).append(p)
    return [{**m, "participants": by_message.get(m["id"], [])} for m in messages]


def _address_forms(addresses: Sequence[str]) -> list[str]:
    forms: set[str] = set()
    for address in addresses:
        normal = normalize_email(address)
        if normal:
            forms |= {normal, unicode_email(normal)}
        forms.add(address.lower())
    return sorted(forms)


# --- newsletter (#138) --------------------------------------------------------------------


async def _newsletter(
    conn: Connection, ctx: OrgContext, contact_id: UUID | None, addresses: Sequence[str]
) -> dict[str, list[dict[str, Any]]]:
    """The subject's newsletter consents (linked or given for one of the addresses), with
    their proof, and the marketing suppressions of the addresses (reason and dates)."""
    try:
        hashes = hashes_of(get_settings(), ctx.org.id, list(addresses))
    except SuppressionKeyMissing:
        hashes = []
    consents = await _all(
        conn,
        "select id, channel, basis, status, source, source_detail, email, consent_text,"
        " consent_text_version, host(ip_address) as ip_address, user_agent, requested_at,"
        " confirmed_at, withdrawn_at, withdrawal_source, expired_at, customer_since,"
        " opt_out_offered_at_collection, created_at from marketing_consents"
        " where organization_id = %s and (person_id = %s or lower(email) = any(%s)"
        " or email_hash = any(%s)) order by requested_at, id",
        (ctx.org.id, contact_id, list(addresses), hashes),
    )
    suppressions = await _all(
        conn,
        "select reason, source, created_at, lifted_at from marketing_suppressions"
        " where organization_id = %s and email_hash = any(%s) order by created_at, id",
        (ctx.org.id, hashes),
    )
    return {"consents": consents, "suppressions": suppressions}


# --- contact ----------------------------------------------------------------------------


def _summary(
    org_name: str, contact: Mapping[str, Any], counts: Counts, retention_months: int
) -> str:
    name = " ".join(p for p in (contact.get("first_name"), contact.get("last_name")) if p)
    collected = str(contact.get("collected_at") or "")[:10]
    detail = contact.get("data_source_detail")
    source = DATA_SOURCE_SV.get(str(contact.get("data_source")), str(contact.get("data_source")))
    basis = LEGAL_BASIS_SV.get(str(contact.get("legal_basis")), str(contact.get("legal_basis")))
    e = html.escape
    rows = "".join(f"<li>{e(k)}: {v}</li>" for k, v in counts.items())
    return f"""<!doctype html>
<html lang="sv"><head><meta charset="utf-8"><title>Registerutdrag</title></head>
<body>
<h1>Registerutdrag från {e(org_name)}</h1>
<h2>Uppgifter om dig</h2>
<p>{e(name or "Kontaktperson")}. Filerna i arkivet innehåller allt {e(org_name)} har
sparat om dig i sitt CRM-system:</p>
<ul>{rows}</ul>
<h2>Varifrån uppgifterna kommer</h2>
<p>{e(source)}{": " + e(str(detail)) if detail else ""}. Insamlade {e(collected)}.</p>
<h2>Rättslig grund</h2>
<p>{e(basis)}.</p>
<h2>Hur länge vi sparar uppgifterna</h2>
<p>Uppgifter som inte har använts på {retention_months} månader gås igenom och tas bort om de
inte längre behövs.</p>
</body></html>
"""


async def export_contact(
    conn: Connection, ctx: OrgContext, contact_id: UUID
) -> tuple[Archive, Counts]:
    cur = await conn.execute(
        "select * from people where organization_id = %s and id = %s", (ctx.org.id, contact_id)
    )
    person = await cur.fetchone()
    if person is None:
        raise ApiError(404, "not_found")
    contact = _plain(dict(person))
    emails = await _all(
        conn,
        "select email, is_primary, label, created_at, deleted_at from person_emails"
        " where organization_id = %s and person_id = %s order by is_primary desc, email",
        (ctx.org.id, contact_id),
    )
    tags = await _all(
        conn,
        "select t.name, l.created_at, l.deleted_at from person_tags l join tags t"
        " on t.id = l.tag_id and t.organization_id = l.organization_id"
        " where l.organization_id = %s and l.person_id = %s order by t.name",
        (ctx.org.id, contact_id),
    )
    history = await _all(
        conn,
        "select occurred_at, entity_type, action, field, old_value, new_value, actor_type,"
        " source from record_events where organization_id = %s and ("
        " (entity_type = 'person' and entity_id = %s)"
        " or (entity_type = 'person_email' and entity_id in"
        "   (select id from person_emails where organization_id = %s and person_id = %s))"
        " or (entity_type = 'person_tag' and entity_id in"
        "   (select id from person_tags where organization_id = %s and person_id = %s))"
        " or (entity_type = 'marketing_consent' and entity_id in"
        "   (select id from marketing_consents where organization_id = %s and person_id = %s)))"
        " order by occurred_at, id",
        (
            ctx.org.id,
            contact_id,
            ctx.org.id,
            contact_id,
            ctx.org.id,
            contact_id,
            ctx.org.id,
            contact_id,
        ),
    )
    company = await _all(
        conn,
        "select id, name, deleted_at from companies where organization_id = %s and id = %s",
        (ctx.org.id, person["company_id"]),
    )
    deals = await _all(
        conn,
        "select d.id, d.name, s.name as stage, d.amount_minor, d.currency, d.closed_at,"
        " d.created_at, d.deleted_at from deals d join pipeline_stages s"
        " on s.id = d.stage_id and s.organization_id = d.organization_id"
        " where d.organization_id = %s and d.primary_contact_id = %s order by d.created_at",
        (ctx.org.id, contact_id),
    )
    quotes = await _all(
        conn,
        "select id, quote_number, title, status, amount_minor, currency, valid_until, sent_at,"
        " decided_at, created_at, deleted_at from quotes"
        " where organization_id = %s and contact_person_id = %s order by created_at, id",
        (ctx.org.id, contact_id),
    )
    # The PDFs of those quotes (#122), every version: named, not included. The person
    # received the document itself; a copy is downloaded from the quote on request.
    pdfs = await _all(
        conn,
        "select target_id as quote_id, file_name, version, size_bytes, created_at, deleted_at"
        " from attachments where organization_id = %s and target_type = 'quote'"
        " and target_id = any(%s::uuid[]) order by target_id, version",
        (ctx.org.id, [quote["id"] for quote in quotes]),
    )
    for quote in quotes:
        quote["pdfs"] = [
            {key: value for key, value in pdf.items() if key != "quote_id"}
            for pdf in pdfs
            if pdf["quote_id"] == quote["id"]
        ]
    tasks = await _all(
        conn,
        "select t.id, t.title, t.description, t.due_date, t.status, t.created_at, t.deleted_at"
        " from tasks t join task_links l on l.task_id = t.id"
        " and l.organization_id = t.organization_id"
        " where t.organization_id = %s and l.person_id = %s order by t.created_at",
        (ctx.org.id, contact_id),
    )
    notes = await _all(
        conn,
        "select n.id, n.title, n.body_text, n.created_at, n.deleted_at from notes n"
        " join note_links l on l.note_id = n.id and l.organization_id = n.organization_id"
        " where n.organization_id = %s and l.person_id = %s order by n.created_at",
        (ctx.org.id, contact_id),
    )
    messages = await _messages(conn, ctx, contact_id, _address_forms([e["email"] for e in emails]))
    # Prepared emails (#74): what a member wrote to the person, sent or not.
    drafts = await _all(
        conn,
        "select id, to_addresses, cc_addresses, subject, body_text, open_method, status,"
        " created_at, sent_at, deleted_at from email_drafts"
        " where organization_id = %s and contact_id = %s order by created_at, id",
        (ctx.org.id, contact_id),
    )
    # Möten (#127): synced meetings the contact took part in; no bodies exist.
    meetings = await _all(
        conn,
        "select e.id, e.subject, e.starts_at, e.ends_at, e.is_all_day, e.is_cancelled,"
        " e.is_online_meeting, p.response_status, p.is_organizer, e.deleted_at"
        " from calendar_events e join calendar_event_participants p"
        " on p.organization_id = e.organization_id and p.event_id = e.id"
        " where e.organization_id = %s and p.person_id = %s order by e.starts_at, e.id",
        (ctx.org.id, contact_id),
    )
    # Utskick (#144): the contact's email in a batch, made into a draft or not.
    batch_items = await _all(
        conn,
        "select i.id, b.name as batch, i.to_email,"
        " coalesce(i.subject_override, i.subject) as subject,"
        " coalesce(i.body_override, i.body_text) as body_text, i.status, i.skip_reason,"
        " i.created_at, i.deleted_at from outreach_batch_items i"
        " join outreach_batches b on b.id = i.batch_id and b.organization_id = i.organization_id"
        " where i.organization_id = %s and i.person_id = %s order by i.created_at, i.id",
        (ctx.org.id, contact_id),
    )
    follow_ups = {
        "follow_ups": await _all(
            conn,
            "select id, kind, attempt_number, due_date, original_due_date, status, resolution,"
            " last_signal, last_signal_at, note, completed_at, created_at, deleted_at"
            " from follow_ups where organization_id = %s and contact_id = %s"
            " order by created_at, id",
            (ctx.org.id, contact_id),
        ),
        "outreach_events": await _all(
            conn,
            "select id, type, channel, recipient_role, occurred_at, source, subject,"
            " voided_at, void_reason, created_at from outreach_events"
            " where organization_id = %s and contact_id = %s order by occurred_at, id",
            (ctx.org.id, contact_id),
        ),
    }
    newsletter = await _newsletter(
        conn, ctx, contact_id, _address_forms([e["email"] for e in emails])
    )
    relations = {
        "company": company[0] if company else None,
        "deals": deals,
        "quotes": quotes,
        "tasks": tasks,
        "notes": notes,
        "tags": tags,
    }
    counts: Counts = {
        "kontakt": 1 + len(emails),
        "historik": len(history),
        "relationer": len(company)
        + len(deals)
        + len(quotes)
        + len(pdfs)
        + len(tasks)
        + len(notes)
        + len(tags),
        "epost": len(messages) + len(drafts) + len(batch_items),
        "uppfoljning": len(follow_ups["follow_ups"]) + len(follow_ups["outreach_events"]),
        "nyhetsbrev": len(newsletter["consents"]) + len(newsletter["suppressions"]),
        "moten": len(meetings),
    }
    settings = await privacy_settings(conn, ctx)
    archive = _zip(
        {
            "kontakt.json": {**contact, "emails": emails},
            "historik.json": history,
            "relationer.json": relations,
            "epost.json": messages,
            "utkast.json": drafts,
            "utskick.json": batch_items,
            "uppfoljning.json": follow_ups,
            "moten.json": meetings,
            "nyhetsbrev.json": newsletter,
            "sammanfattning.html": _summary(
                ctx.org.name, contact, counts, settings.stale_after_months
            ),
        }
    )
    return archive, counts


# --- e-mail-only subject ----------------------------------------------------------------


async def export_email(conn: Connection, ctx: OrgContext, email: str) -> tuple[Archive, Counts]:
    """An address that is only a participant of synced e-mail (no contact, no member)."""
    normal = normalize_email(email)
    if normal is None:
        raise ApiError(422, "invalid_field", details={"field": "email"})
    messages = await _messages(conn, ctx, None, _address_forms([normal]))
    newsletter = await _newsletter(conn, ctx, None, _address_forms([normal]))
    counts: Counts = {
        "epost": len(messages),
        "nyhetsbrev": len(newsletter["consents"]) + len(newsletter["suppressions"]),
    }
    return _zip({"epost.json": messages, "nyhetsbrev.json": newsletter}), counts


# --- member (user) ----------------------------------------------------------------------


async def export_user(conn: Connection, ctx: OrgContext, user_id: UUID) -> tuple[Archive, Counts]:
    memberships = await _all(
        conn,
        "select role, status, title, joined_at, deactivated_at, previous_role, last_seen_at,"
        " created_at from memberships where organization_id = %s and user_id = %s",
        (ctx.org.id, user_id),
    )
    if not memberships:
        raise ApiError(404, "not_found")
    profile = await _all(
        conn,
        # Never password_hash: the extract lists what we hold, not the secrets themselves.
        "select id, email, display_name, locale, ui_font, is_active, last_login_at,"
        " created_at from users where id = %s",
        (user_id,),
    )
    owned: dict[str, list[dict[str, Any]]] = {}
    for table, column in (
        ("companies", "name"),
        ("people", "concat_ws(' ', first_name, last_name)"),
        ("deals", "name"),
    ):
        owned[table] = await _all(
            conn,
            f"select id, {column} as name, deleted_at from {table}"  # noqa: S608 - fixed names
            " where organization_id = %s and owner_user_id = %s order by created_at",
            (ctx.org.id, user_id),
        )
    owned["tasks"] = await _all(
        conn,
        "select id, title as name, deleted_at from tasks where organization_id = %s"
        " and assignee_user_id = %s order by created_at",
        (ctx.org.id, user_id),
    )
    audit = await _all(
        conn,
        "select occurred_at, action from audit_log where organization_id = %s"
        " and actor_user_id = %s order by occurred_at, id",
        (ctx.org.id, user_id),
    )
    mailboxes = await _all(
        conn,
        "select a.email_address, a.provider, a.status, a.last_synced_at, l.sync_enabled,"
        " l.created_at as linked_at, l.deleted_at as unlinked_at"
        " from mail_account_org_links l join mail_accounts a on a.id = l.mail_account_id"
        " where l.organization_id = %s and l.user_id = %s",
        (ctx.org.id, user_id),
    )
    counts: Counts = {
        "profil": len(profile),
        "medlemskap": len(memberships),
        "poster": sum(len(v) for v in owned.values()),
        "granskningslogg": len(audit),
        "postlada": len(mailboxes),
    }
    archive = _zip(
        {
            "profil.json": profile[0] if profile else {},
            "medlemskap.json": memberships,
            "poster.json": owned,
            "granskningslogg.json": audit,
            "postlada.json": mailboxes,
        }
    )
    return archive, counts


# --- finding the subject ----------------------------------------------------------------


async def find_subjects(conn: Connection, ctx: OrgContext, email: str) -> dict[str, Any]:
    """Contacts and members of this organization with the address, and how many synced
    messages have it as a participant without being linked to a contact."""
    normal = normalize_email(email)
    if normal is None:
        raise ApiError(422, "invalid_field", details={"field": "email"})
    forms = _address_forms([normal])
    contacts = await _all(
        conn,
        "select distinct p.id, nullif(concat_ws(' ', p.first_name, p.last_name), '') as name,"
        " p.deleted_at from people p join person_emails e"
        " on e.person_id = p.id and e.organization_id = p.organization_id"
        " where p.organization_id = %s and lower(e.email) = any(%s)",
        (ctx.org.id, forms),
    )
    users = await _all(
        conn,
        "select u.id, u.display_name as name, m.status from users u join memberships m"
        " on m.user_id = u.id where m.organization_id = %s and lower(u.email) = any(%s)",
        (ctx.org.id, forms),
    )
    cur = await conn.execute(
        "select count(distinct email_message_id) as n from email_participants"
        " where organization_id = %s and contact_id is null and lower(address) = any(%s)",
        (ctx.org.id, forms),
    )
    row = await cur.fetchone()
    return {
        "email": normal,
        "contacts": contacts,
        "users": users,
        "unlinked_messages": int(row["n"]) if row else 0,
    }
