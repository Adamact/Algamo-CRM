"""Permanent erasure of a contact person (GDPR art. 17, #116).

The one exception to R4 ("nothing is hard-deleted"). The orchestration here is thin: it
works out what belongs to the subject and calls the database functions of migration 0042,
which enforce the rules (an erasure must be begun and logged, only allowlisted tables,
only rows of the transaction's organization). Everything runs in the caller's single
transaction:

1. the contact row is locked; contacts merged into it are the same person and go too;
2. `crm_gdpr_begin_erasure` writes the `gdpr_erasure_log` row;
3. synced messages the subject took part in (from, to, cc or bcc; by contact link or by
   address) are deleted whole, with their participants and sources; other messages of the
   same conversation stay;
4. links to notes and tasks are deleted; a note or task linked to nobody else is deleted
   too, one that is also linked to other records is kept and listed for the admin to
   review by hand ("Anteckningar som kan nämna personen");
5. tags, favorites and addresses are deleted; deals and quotes keep their company and
   lose the contact link; staged import values and merge snapshots are cleared;
6. the contact rows are deleted. Every deleted row's history values are redacted first;
7. one suppression per address, the `gdpr.erasure` audit entry, and the journal line
   (crm.gdpr.journal) before the commit.

Newsletter consents (#138) linked to the contact or given for one of their addresses are
deleted with everything else (consent text, IP address and user agent included), and each
address gets an `erased` marketing suppression unless an open one exists; earlier
marketing suppressions are never touched. An erasure with the reason
`unconfirmed_signup_purge` (#143: a signup that was never confirmed, purged for data
minimisation) deletes the same rows but adds no suppression of either kind and journals
no addresses: the person never objected and may sign up again.

Prepared drafts (#74) for the subject, or with one of their addresses as a recipient,
are deleted with the messages, and so are the subject's follow-ups and outreach events
(#87). The PDFs of the subject's quotes (#122: an offert names its contact person) are
deleted with their rows: the row holds the file's key, so the stored file is unreadable
from the commit on, and the daily sweep (crm.attachments.service.sweep_files) deletes it
from the disk. The CRM never touches the
member's actual mailbox: copies there are deleted in Outlook by the member.
"""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final
from uuid import UUID

from psycopg import sql

from crm.audit.service import log_audit_as
from crm.core import clock
from crm.core.config import Settings
from crm.core.logging import request_id_var
from crm.follow_ups.engine import follow_up_data_for_contacts
from crm.gdpr import journal, suppression
from crm.gdpr.email_hash import email_hash, normalize_email, suppression_key, unicode_email
from crm.imports.retention import erase_import_data_for_record
from crm.inbound.retention import erase_inbound_data_for_person
from crm.merge.service import scrub_merge_snapshots_for_record
from crm.newsletter import consent as newsletter
from crm.newsletter import esp_connection
from crm.newsletter.signup_endpoints import erase_signup_data
from crm.tenant.tx import Connection
from crm.webhooks.retention import erase_webhook_data_for_person

# Mirrors the rows of gdpr_erasable_tables (migration 0042); a test compares the two.
ERASABLE_TABLES: Final[tuple[str, ...]] = (
    "people",
    "person_emails",
    "person_tags",
    "note_links",
    "notes",
    "task_links",
    "tasks",
    "favorites",
    "email_messages",
    "email_participants",
    "email_message_sources",
    "email_drafts",
    "follow_ups",
    "outreach_events",
    "marketing_consents",
    "attachments",
    "calendar_event_participants",
    "calendar_events",
    "outreach_batch_items",
)

# The reasons an admin chooses in the erasure dialog.
REASONS: Final[tuple[str, ...]] = ("subject_request", "objection", "retention", "other")
# Set by code only (#143): an unconfirmed newsletter signup purged for data minimisation.
UNCONFIRMED_SIGNUP_PURGE: Final = "unconfirmed_signup_purge"
ALL_REASONS: Final[tuple[str, ...]] = (*REASONS, UNCONFIRMED_SIGNUP_PURGE)
CONFIRMATION: Final = "RADERA"
STATEMENT_TIMEOUT: Final = "120s"


class ContactNotFound(Exception):
    """No such contact in this organization (or it was erased a moment ago)."""


@dataclass
class Plan:
    """What an erasure of one contact removes. Ids only; nothing here is shown as is."""

    contact_id: UUID
    person_ids: list[UUID]
    addresses: list[str]
    email_ids: list[UUID] = field(default_factory=list)
    message_ids: list[UUID] = field(default_factory=list)
    shared_message_count: int = 0
    participant_ids: list[UUID] = field(default_factory=list)
    source_ids: list[UUID] = field(default_factory=list)
    draft_ids: list[UUID] = field(default_factory=list)
    follow_up_ids: list[UUID] = field(default_factory=list)
    outreach_event_ids: list[UUID] = field(default_factory=list)
    note_link_ids: list[UUID] = field(default_factory=list)
    note_ids: list[UUID] = field(default_factory=list)
    notes_to_review: list[dict[str, Any]] = field(default_factory=list)
    task_link_ids: list[UUID] = field(default_factory=list)
    task_ids: list[UUID] = field(default_factory=list)
    tasks_kept: int = 0
    tag_ids: list[UUID] = field(default_factory=list)
    favorite_ids: list[UUID] = field(default_factory=list)
    deal_ids: list[UUID] = field(default_factory=list)
    quote_ids: list[UUID] = field(default_factory=list)
    attachment_ids: list[UUID] = field(default_factory=list)
    # Möten (#127): the subject's participant rows, and meetings with no other external
    # participant (the subject line may name them). Not counted separately.
    calendar_participant_ids: list[UUID] = field(default_factory=list)
    calendar_event_ids: list[UUID] = field(default_factory=list)
    # The person's rows in outreach batches (#144): the batch's copy of the email it
    # prepared for them. Not counted apart: they are the drafts' text.
    batch_item_ids: list[UUID] = field(default_factory=list)
    # Public API responses kept for Idempotency-Key replays (#136) that show the person, or
    # a note or task erased with them. Not counted: a cache, not a category of data.
    idempotency_ids: list[UUID] = field(default_factory=list)
    marketing_consent_ids: list[UUID] = field(default_factory=list)
    history_events: int = 0

    def counts(self) -> dict[str, int]:
        """Counts per category, as the dialog shows them and the logs keep them."""
        return {
            "contacts": len(self.person_ids),
            "email_addresses": len(self.email_ids),
            "notes": len(self.note_ids),
            "notes_to_review": len(self.notes_to_review),
            "tasks": len(self.task_ids),
            "tasks_kept": self.tasks_kept,
            "files": len(self.attachment_ids),
            "email_messages": len(self.message_ids),
            "email_messages_shared": self.shared_message_count,
            "email_drafts": len(self.draft_ids),
            # Follow-ups and the outreach events they were built from.
            "follow_ups": len(self.follow_up_ids) + len(self.outreach_event_ids),
            "deals_unlinked": len(self.deal_ids),
            "quotes_unlinked": len(self.quote_ids),
            "tags": len(self.tag_ids),
            "favorites": len(self.favorite_ids),
            "newsletter_consents": len(self.marketing_consent_ids),
            "history_events": self.history_events,
        }


@dataclass(frozen=True)
class Result:
    erasure_id: UUID
    counts: dict[str, int]
    notes_to_review: list[dict[str, Any]]
    email_hashes: list[str]


async def _ids(conn: Connection, query: str, params: tuple[Any, ...]) -> list[UUID]:
    cur = await conn.execute(query.encode(), params)
    return [row["id"] for row in await cur.fetchall()]


def address_forms(addresses: list[str]) -> list[str]:
    """Every spelling an address may be stored in: as typed, normalized and with a
    Unicode domain, lower-cased."""
    forms: set[str] = set()
    for address in addresses:
        forms.add(address.strip().lower())
        normal = normalize_email(address)
        if normal:
            forms |= {normal, unicode_email(normal)}
    return sorted(form for form in forms if form)


async def build_plan(
    conn: Connection, org_id: UUID, contact_id: UUID, *, lock: bool = False
) -> Plan:
    """Find everything that belongs to the contact. Raises ContactNotFound. With `lock`
    the contact row is locked for the rest of the transaction."""
    if lock:
        cur = await conn.execute(
            "select id from people where id = %s and organization_id = %s for update",
            (contact_id, org_id),
        )
    else:
        cur = await conn.execute(
            "select id from people where id = %s and organization_id = %s", (contact_id, org_id)
        )
    if await cur.fetchone() is None:
        raise ContactNotFound(str(contact_id))

    # Contacts merged into this one (#62) are the same person.
    person_ids = await _ids(
        conn,
        "with recursive same(id) as ("
        " select %s::uuid"
        " union select p.id from people p join same s on p.merged_into_id = s.id"
        " where p.organization_id = %s"
        ") select id from same",
        (contact_id, org_id),
    )
    cur = await conn.execute(
        "select id, email from person_emails where organization_id = %s and person_id = any(%s)",
        (org_id, person_ids),
    )
    emails = await cur.fetchall()
    plan = Plan(contact_id, person_ids, [row["email"] for row in emails])
    plan.email_ids = [row["id"] for row in emails]
    forms = address_forms(plan.addresses)

    plan.message_ids = await _ids(
        conn,
        "select m.id from email_messages m where m.organization_id = %s and ("
        " lower(m.from_address) = any(%s) or exists ("
        "  select 1 from email_participants p where p.organization_id = m.organization_id"
        "  and p.email_message_id = m.id"
        "  and (p.contact_id = any(%s) or lower(p.address) = any(%s))))",
        (org_id, forms, person_ids, forms),
    )
    if plan.message_ids:
        plan.participant_ids = await _ids(
            conn,
            "select id from email_participants where organization_id = %s"
            " and email_message_id = any(%s)",
            (org_id, plan.message_ids),
        )
        plan.source_ids = await _ids(
            conn,
            "select id from email_message_sources where organization_id = %s"
            " and email_message_id = any(%s)",
            (org_id, plan.message_ids),
        )
        cur = await conn.execute(
            "select count(distinct email_message_id) as n from email_participants"
            " where organization_id = %s and email_message_id = any(%s)"
            " and not (coalesce(contact_id = any(%s), false) or lower(address) = any(%s))"
            " and member_user_id is null",
            (org_id, plan.message_ids, person_ids, forms),
        )
        row = await cur.fetchone()
        plan.shared_message_count = int(row["n"]) if row else 0

    plan.draft_ids = await _ids(
        conn,
        "select id from email_drafts where organization_id = %s and ("
        " contact_id = any(%s) or to_addresses && %s::text[] or cc_addresses && %s::text[])",
        (org_id, person_ids, forms, forms),
    )

    plan.follow_up_ids, plan.outreach_event_ids = await follow_up_data_for_contacts(
        conn, org_id, person_ids
    )

    for kind in ("note", "task"):
        links, parent = f"{kind}_links", f"{kind}_id"
        link_rows = await conn.execute(
            sql.SQL(
                "select l.id, l.{parent} as parent_id, exists ("
                " select 1 from {links} o where o.organization_id = l.organization_id"
                " and o.{parent} = l.{parent}"
                " and (o.person_id is null or not (o.person_id = any(%s)))) as shared"
                " from {links} l where l.organization_id = %s and l.person_id = any(%s)"
            ).format(parent=sql.Identifier(parent), links=sql.Identifier(links)),
            (person_ids, org_id, person_ids),
        )
        rows = await link_rows.fetchall()
        own = sorted({row["parent_id"] for row in rows if not row["shared"]}, key=str)
        shared = sorted({row["parent_id"] for row in rows if row["shared"]}, key=str)
        if kind == "note":
            plan.note_link_ids = [row["id"] for row in rows]
            plan.note_ids = own
            if shared:
                cur = await conn.execute(
                    "select id, title from notes where organization_id = %s and id = any(%s)"
                    " order by created_at",
                    (org_id, shared),
                )
                plan.notes_to_review = [
                    {"id": str(row["id"]), "title": row["title"]} for row in await cur.fetchall()
                ]
        else:
            plan.task_link_ids = [row["id"] for row in rows]
            plan.task_ids = own
            plan.tasks_kept = len(shared)

    plan.tag_ids = await _ids(
        conn,
        "select id from person_tags where organization_id = %s and person_id = any(%s)",
        (org_id, person_ids),
    )
    plan.favorite_ids = await _ids(
        conn,
        "select id from favorites where organization_id = %s and target_type = 'person'"
        " and target_id = any(%s)",
        (org_id, person_ids),
    )
    plan.deal_ids = await _ids(
        conn,
        "select id from deals where organization_id = %s and primary_contact_id = any(%s)",
        (org_id, person_ids),
    )
    # Quotes keep what was offered, without the contact person (like deals).
    plan.quote_ids = await _ids(
        conn,
        "select id from quotes where organization_id = %s and contact_person_id = any(%s)",
        (org_id, person_ids),
    )
    # Their PDFs, every version, deleted ones included (#122).
    plan.attachment_ids = await _ids(
        conn,
        "select id from attachments where organization_id = %s and target_type = 'quote'"
        " and target_id = any(%s)",
        (org_id, plan.quote_ids),
    )
    plan.calendar_participant_ids = await _ids(
        conn,
        "select id from calendar_event_participants where organization_id = %s"
        " and (person_id = any(%s) or email = any(%s))",
        (org_id, person_ids, forms),
    )
    plan.calendar_event_ids = await _ids(
        conn,
        "select e.id from calendar_events e where e.organization_id = %s and exists ("
        "  select 1 from calendar_event_participants p where p.organization_id = e.organization_id"
        "  and p.event_id = e.id and p.id = any(%s)"
        ") and not exists ("
        "  select 1 from calendar_event_participants o where o.organization_id = e.organization_id"
        "  and o.event_id = e.id and o.user_id is null and not (o.id = any(%s))"
        ")",
        (org_id, plan.calendar_participant_ids, plan.calendar_participant_ids),
    )
    if plan.calendar_event_ids:
        plan.calendar_participant_ids = sorted(
            {
                *plan.calendar_participant_ids,
                *await _ids(
                    conn,
                    "select id from calendar_event_participants where organization_id = %s"
                    " and event_id = any(%s)",
                    (org_id, plan.calendar_event_ids),
                ),
            },
            key=str,
        )
    plan.batch_item_ids = await _ids(
        conn,
        "select id from outreach_batch_items where organization_id = %s and person_id = any(%s)",
        (org_id, person_ids),
    )
    erased_ids = [*person_ids, *plan.note_ids, *plan.task_ids]
    plan.idempotency_ids = await _ids(
        conn,
        "select id from api_idempotency_keys where organization_id = %s"
        " and response_body::text like any(%s)",
        (org_id, [f"%{erased}%" for erased in erased_ids]),
    )
    # Newsletter consents (#138): linked to the contact or given for one of the addresses.
    plan.marketing_consent_ids = await _ids(
        conn,
        "select id from marketing_consents where organization_id = %s"
        " and (person_id = any(%s) or lower(email) = any(%s))",
        (org_id, person_ids, forms),
    )
    cur = await conn.execute(
        "select count(*) as n from record_events where organization_id = %s"
        " and entity_id = any(%s)",
        (
            org_id,
            [
                *person_ids,
                *plan.email_ids,
                *plan.tag_ids,
                *plan.draft_ids,
                *plan.marketing_consent_ids,
            ],
        ),
    )
    row = await cur.fetchone()
    plan.history_events = int(row["n"]) if row else 0
    return plan


async def preview(conn: Connection, org_id: UUID, contact_id: UUID) -> dict[str, Any]:
    """Counts per category for the "Radera permanent" dialog. Changes nothing."""
    plan = await build_plan(conn, org_id, contact_id)
    return {"counts": plan.counts(), "notes_to_review": plan.notes_to_review}


async def _delete(conn: Connection, table: str, ids: list[UUID]) -> int:
    if not ids:
        return 0
    cur = await conn.execute(
        "select crm_gdpr_delete_rows(%s::regclass, %s) as n", (f"public.{table}", ids)
    )
    row = await cur.fetchone()
    return int(row["n"]) if row else 0


def subject_hashes(settings: Settings, org_id: UUID, addresses: list[str]) -> list[str]:
    """One keyed hash per distinct address of the subject (strings that are not addresses
    are skipped)."""
    hashes: dict[str, None] = {}
    for address in addresses:
        try:
            hashes[email_hash(settings, org_id, address)] = None
        except ValueError:
            continue
    return list(hashes)


async def erase(
    conn: Connection,
    settings: Settings,
    org_id: UUID,
    contact_id: UUID,
    *,
    reason: str,
    note: str | None,
    actor_user_id: UUID | None,
    erasure_id: UUID | None = None,
    extra_hashes: tuple[str, ...] = (),
    journal_dir: Path | None = None,
) -> Result:
    """Erase the contact in the caller's transaction (organization context set). With
    `journal_dir` the journal line is appended last, before the caller commits, and a
    JournalError aborts the erasure. A replay passes `erasure_id` and no journal."""
    if reason not in ALL_REASONS:
        raise ValueError(f"unknown erasure reason {reason!r}")
    suppress = reason != UNCONFIRMED_SIGNUP_PURGE
    suppression_key(settings)  # SuppressionKeyMissing before anything is touched
    await conn.execute(
        sql.SQL("set local statement_timeout = {}").format(sql.Literal(STATEMENT_TIMEOUT))
    )
    plan = await build_plan(conn, org_id, contact_id, lock=True)
    hashes = list(dict.fromkeys([*subject_hashes(settings, org_id, plan.addresses), *extra_hashes]))
    # A consent given for one of the addresses but stored under another spelling.
    plan.marketing_consent_ids = list(
        dict.fromkeys(
            [
                *plan.marketing_consent_ids,
                *await newsletter.consent_ids_for_subject(conn, org_id, plan.person_ids, hashes),
            ]
        )
    )

    cur = await conn.execute(
        "select crm_gdpr_begin_erasure(%s, %s, %s, %s, %s, %s) as id",
        (contact_id, hashes, reason, actor_user_id, note, erasure_id),
    )
    row = await cur.fetchone()
    assert row is not None  # noqa: S101 - the function returns the id or raises
    begun: UUID = row["id"]

    # Children before parents, so no foreign key ever points at a deleted row.
    # Follow-ups and outreach events first: drafts and messages they point at follow.
    await _delete(conn, "follow_ups", plan.follow_up_ids)
    await _delete(conn, "outreach_events", plan.outreach_event_ids)
    await _delete(conn, "email_drafts", plan.draft_ids)
    await _delete(conn, "attachments", plan.attachment_ids)
    await _delete(conn, "calendar_event_participants", plan.calendar_participant_ids)
    await _delete(conn, "calendar_events", plan.calendar_event_ids)
    await _delete(conn, "outreach_batch_items", plan.batch_item_ids)
    await _delete(conn, "email_message_sources", plan.source_ids)
    await _delete(conn, "email_participants", plan.participant_ids)
    await _delete(conn, "email_messages", plan.message_ids)
    await _delete(conn, "note_links", plan.note_link_ids)
    await _delete(conn, "notes", plan.note_ids)
    await _delete(conn, "task_links", plan.task_link_ids)
    await _delete(conn, "tasks", plan.task_ids)
    await _delete(conn, "person_tags", plan.tag_ids)
    await _delete(conn, "favorites", plan.favorite_ids)
    await _delete(conn, "marketing_consents", plan.marketing_consent_ids)
    await _delete(conn, "person_emails", plan.email_ids)
    if plan.deal_ids:
        await conn.execute(
            "update deals set primary_contact_id = null, updated_by_user_id = %s"
            " where organization_id = %s and id = any(%s)",
            (actor_user_id, org_id, plan.deal_ids),
        )
    if plan.idempotency_ids:
        # crm_app may delete these itself (the purge does); a replay then runs again.
        await conn.execute(
            "delete from api_idempotency_keys where organization_id = %s and id = any(%s)",
            (org_id, plan.idempotency_ids),
        )
    if plan.quote_ids:
        await conn.execute(
            "update quotes set contact_person_id = null, updated_by_user_id = %s"
            " where organization_id = %s and id = any(%s)",
            (actor_user_id, org_id, plan.quote_ids),
        )
    for person_id in plan.person_ids:
        await erase_import_data_for_record(conn, org_id, person_id)
        await erase_inbound_data_for_person(conn, org_id, person_id, plan.addresses)
        await erase_webhook_data_for_person(conn, org_id, person_id)
        await scrub_merge_snapshots_for_record(conn, org_id, "person", person_id)
    await erase_signup_data(conn, org_id, plan.person_ids, hashes)
    await conn.execute(
        "update people set merged_into_id = null where organization_id = %s and id = any(%s)"
        " and merged_into_id is not null",
        (org_id, plan.person_ids),
    )
    await _delete(conn, "people", plan.person_ids)

    counts = plan.counts()
    await conn.execute("select crm_gdpr_finish_erasure(%s::jsonb)", (_json(counts),))
    if suppress:
        await suppression.add_suppressions(
            conn, org_id, hashes, reason=reason, created_by=actor_user_id
        )
        await newsletter.add_erased_suppressions(conn, org_id, hashes, actor_user_id=actor_user_id)
    # The ESP contact (#141): the link lost its person with the delete above; the next
    # minute's sync deletes the contact in the ESP by address, then the link.
    await esp_connection.request_sync(conn, org_id)
    await log_audit_as(
        conn,
        organization_id=org_id,
        actor_user_id=actor_user_id,
        actor_type="user" if actor_user_id else "system",
        request_id=request_id_var.get(),
        action="gdpr.erasure_replayed" if erasure_id else "gdpr.erasure",
        target=("person", contact_id),
        metadata={"erasure_id": str(begun), "reason": reason, "counts": counts},
    )
    if journal_dir is not None:
        journal.append(
            journal_dir,
            journal.entry_for(
                begun,
                org_id,
                contact_id,
                hashes if suppress else [],
                clock.now(),
                suppress=suppress,
            ),
        )
    return Result(begun, counts, plan.notes_to_review, hashes)


def _json(value: dict[str, int]) -> str:
    import json

    return json.dumps(value)
