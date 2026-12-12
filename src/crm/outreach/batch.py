"""Outreach batches (#144): the preview, the member's edits, start, cancel and retry.

    batch_id = await create_preview(conn, ctx, settings, PreviewRequest(...))
    await update_item(conn, ctx, batch_id, item_id, ItemChanges(excluded=True))
    await start(conn, ctx, settings, batch_id)   # then enqueue `outreach_batch`

The preview is a snapshot. The recipients (a selection of contacts or companies, or a
saved view resolved once) and every recipient's rendered email are stored, so the member
reviews exactly what the drafts will say. A company stands for its primary contact: the
first-added live contact with an email address (else the first-added live contact).

Skip rules (`skip_reason`): the newsletter epic's `batch_draft_skip_reason` (#138: no
address, "Kontakta inte", "Ej intresserad", suppressed, deleted), plus
`duplicate_in_batch` (an address already in the batch, such as a shared info@ box) and
`open_draft_exists` (an unsent CRM draft to the contact). They are checked when the
preview is made, again when the batch starts, and again by the job before each draft.
An item whose variables have no value and no fallback is `missing_variable` until the
member writes its text or excludes it; the batch cannot start before that.

Only the member who made a batch may change, start, cancel or retry it: its drafts go to
that member's own mailbox. Every member of the organization sees the batches and reports.
"""

import re
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from crm.audit.service import log_audit
from crm.core import clock
from crm.core.config import Settings
from crm.core.errors import ApiError
from crm.core.text import normalize_email
from crm.kunder.view_config import ViewConfig
from crm.kunder.views import visible_view
from crm.mail import drafts as mail_drafts
from crm.mail.templates.render import render_template
from crm.mail.templates.repo import (
    check_variables,
    last_outreach,
    live_template,
    organization_values,
)
from crm.mail.templates.variables import TemplateValues
from crm.newsletter.eligibility import batch_draft_skip_reason
from crm.outreach.entity import BATCH, ITEM
from crm.records.filters import Filter
from crm.records.query import matching_ids
from crm.tenant.context import OrgContext
from crm.tenant.settings import get_org_settings, register_settings_section
from crm.tenant.tx import Connection

FOLDER_NAME = "CRM-utskick"
NAME_LIMIT = 200
SUBJECT_LIMIT = 255
BODY_LIMIT = 20000
# Drafts that are still open: the member has not sent or deleted them.
OPEN_DRAFT_STATUSES = ("pending", "created", "unknown")
# Skip reasons the member cannot undo in the preview (they are facts about the contact).
RULE_REASONS = (
    "no_email",
    "do_not_contact",
    "not_interested",
    "suppressed",
    "deleted",
    "duplicate_in_batch",
    "open_draft_exists",
)
ACTIVE = ("queued", "running")
LIST_LIMIT = 100


class OutreachSettings(BaseModel):
    """`batch_max_size`: recipients per batch. `batch_daily_draft_cap`: batch drafts per
    member and day (the organization's local day), across batches. No settings page yet:
    `PATCH /settings/sections/outreach` (admins)."""

    batch_max_size: int = Field(default=50, ge=1, le=200)
    batch_daily_draft_cap: int = Field(default=200, ge=1, le=1000)


OUTREACH_SETTINGS = register_settings_section("outreach", OutreachSettings)


async def outreach_settings(conn: Connection, ctx: OrgContext) -> OutreachSettings:
    found = await get_org_settings(conn, ctx, "outreach")
    assert isinstance(found, OutreachSettings)  # noqa: S101 - the registered model
    return found


def invalid(field: str, reason: str = "invalid") -> ApiError:
    return ApiError(422, "invalid_field", details={"field": field, "reason": reason})


# --- the preview ------------------------------------------------------------------------


@dataclass(frozen=True)
class PreviewRequest:
    entity_type: str = "person"
    ids: tuple[UUID, ...] | None = None
    saved_view_id: UUID | None = None
    # "Markera alla som matchar" (#44): the table's search and filters, resolved once.
    search: str | None = None
    filters: tuple[Filter, ...] | None = None
    template_id: UUID | None = None
    subject: str | None = None
    body: str | None = None
    name: str | None = None


@dataclass(frozen=True)
class Text:
    template_id: UUID | None
    subject: str
    body: str
    language: str | None


async def _text(conn: Connection, ctx: OrgContext, request: PreviewRequest) -> Text:
    if request.template_id is not None:
        template = await live_template(conn, ctx, request.template_id)
        return Text(template["id"], template["subject"], template["body"], template["language"])
    subject = " ".join((request.subject or "").split())
    body = (request.body or "").strip("\n")
    if not subject or len(subject) > SUBJECT_LIMIT:
        raise invalid("subject", "too_long" if subject else "required")
    if not body.strip() or len(body) > BODY_LIMIT:
        raise invalid("body", "too_long" if body.strip() else "required")
    check_variables(subject, body)
    return Text(None, subject, body, None)


def _too_large(limit: int) -> ApiError:
    # "Max {n} mottagare per utskick - minska urvalet."
    return ApiError(422, "batch_too_large", details={"max": limit})


async def _selection(
    conn: Connection, ctx: OrgContext, request: PreviewRequest, limit: int
) -> tuple[str, list[UUID]]:
    """The entity type and the selected ids in order, at most `limit`. Ids that are not
    this organization's are 404, like a record that does not exist."""
    if request.saved_view_id is not None:
        view = await visible_view(conn, ctx, request.saved_view_id)
        if view["object_type"] not in ("person", "company"):
            raise invalid("saved_view_id", "not_contacts")
        config = ViewConfig.model_validate(view["config"])
        ids = await matching_ids(
            conn,
            ctx,
            view["object_type"],
            search=config.search or None,
            filters=config.filters,
            limit=limit,
        )
        if len(ids) > limit:
            raise _too_large(limit)
        return view["object_type"], ids
    if request.entity_type not in ("person", "company"):
        raise invalid("entity_type")
    if request.filters is not None:
        ids = await matching_ids(
            conn,
            ctx,
            request.entity_type,
            search=request.search,
            filters=list(request.filters),
            limit=limit,
        )
        if len(ids) > limit:
            raise _too_large(limit)
        return request.entity_type, ids
    # In the order given; a contact selected twice is kept twice ("Finns redan i urvalet").
    ids = list(request.ids or ())
    if not ids:
        raise invalid("ids", "required")
    if len(ids) > limit:
        raise _too_large(limit)
    table = "people" if request.entity_type == "person" else "companies"
    # `table` is one of two literals, never input.
    cur = await conn.execute(
        f"select id from {table} where organization_id = %s and id = any(%s)",  # noqa: S608
        (ctx.org.id, ids),
    )
    if len(await cur.fetchall()) != len(set(ids)):
        raise ApiError(404, "not_found")
    return request.entity_type, ids


async def _primary_contacts(
    conn: Connection, ctx: OrgContext, company_ids: list[UUID]
) -> list[UUID]:
    """Each company's primary contact, in the companies' order; companies without a live
    contact have none."""
    cur = await conn.execute(
        "select distinct on (p.company_id) p.company_id, p.id from people p"
        " where p.organization_id = %s and p.company_id = any(%s) and p.deleted_at is null"
        " and p.merged_into_id is null"
        " order by p.company_id, exists (select 1 from person_emails e"
        "   where e.organization_id = p.organization_id and e.person_id = p.id"
        "   and e.is_primary and e.deleted_at is null) desc, p.created_at, p.id",
        (ctx.org.id, company_ids),
    )
    by_company = {row["company_id"]: row["id"] for row in await cur.fetchall()}
    return [by_company[c] for c in company_ids if c in by_company]


async def _people(conn: Connection, ctx: OrgContext, ids: list[UUID]) -> dict[UUID, dict[str, Any]]:
    cur = await conn.execute(
        "select p.id, p.first_name, p.last_name, p.job_title, p.preferred_language,"
        " c.name as company_name, e.email"
        " from people p"
        " left join companies c on c.organization_id = p.organization_id"
        "   and c.id = p.company_id and c.deleted_at is null"
        " left join person_emails e on e.organization_id = p.organization_id"
        "   and e.person_id = p.id and e.is_primary and e.deleted_at is null"
        " where p.organization_id = %s and p.id = any(%s)",
        (ctx.org.id, ids),
    )
    return {row["id"]: dict(row) for row in await cur.fetchall()}


async def _open_drafts(
    conn: Connection, ctx: OrgContext, person_ids: list[UUID], own: list[UUID]
) -> set[UUID]:
    """The contacts with an unsent CRM draft, other than the drafts `own` (the batch's)."""
    cur = await conn.execute(
        "select distinct contact_id from email_drafts where organization_id = %s"
        " and contact_id = any(%s) and status = any(%s) and deleted_at is null"
        " and not (id = any(%s))",
        (ctx.org.id, person_ids, list(OPEN_DRAFT_STATUSES), own),
    )
    return {row["contact_id"] for row in await cur.fetchall()}


def _language(text: Text, person: dict[str, Any], ctx: OrgContext) -> str:
    """The language dates and other variables are written in: the template's, else the
    contact's preferred language when the CRM has it, else the organization's."""
    if text.language:
        return text.language
    preferred = person.get("preferred_language")
    return preferred if preferred in ("sv", "en") else ctx.org.default_locale


async def _render(
    conn: Connection,
    ctx: OrgContext,
    text: Text,
    person: dict[str, Any],
    organization: dict[str, Any],
) -> dict[str, Any]:
    values = TemplateValues(
        contact={k: person[k] for k in ("first_name", "last_name", "job_title")},
        company={"name": person["company_name"]} if person["company_name"] else None,
        sender={"name": ctx.user.display_name},
        organization=organization,
        extra={
            "language": _language(text, person, ctx),
            "attempt": 1,
            **await last_outreach(conn, ctx, person["id"]),
        },
    )
    subject = render_template(text.subject, "", values)
    body = render_template("", text.body, values)
    return {
        "subject": subject.subject[:SUBJECT_LIMIT] or None,
        "body_text": body.body_text,
        "missing_subject": without_fallback(text.subject, subject.missing),
        "missing_body": without_fallback(text.body, body.missing),
    }


_TOKEN = re.compile(r"\{\{|\}\}|\{([^{}]*)\}")


def without_fallback(text: str, missing: tuple[str, ...]) -> list[str]:
    """The missing variables that `text` uses without a fallback: those leave a hole. A
    variable with one ("{foretag.namn|er}") is fine without a value."""
    bare = {
        match.group(1).strip()
        for match in _TOKEN.finditer(text)
        if match.group(1) is not None and "|" not in match.group(1)
    }
    return [key for key in missing if key in bare]


def _missing(item: dict[str, Any]) -> list[str]:
    """The variables still without a value: those of the parts the member did not write."""
    out = [] if item.get("subject_override") else list(item.get("missing_subject") or [])
    if not item.get("body_override"):
        out += [k for k in item.get("missing_body") or [] if k not in out]
    return out


@dataclass(frozen=True)
class Recipient:
    person_id: UUID
    person: dict[str, Any]
    email: str | None
    reason: str | None


async def recipients(
    conn: Connection, ctx: OrgContext, settings: Settings, request: PreviewRequest
) -> list[Recipient]:
    """The selection's contacts in order, each with the skip rule that leaves them out
    (or None). The wizard's first step ("{n} får ett utkast") shows these before any text
    is chosen; `create_preview` stores them."""
    limits = await outreach_settings(conn, ctx)
    entity_type, ids = await _selection(conn, ctx, request, limits.batch_max_size)
    person_ids = await _primary_contacts(conn, ctx, ids) if entity_type == "company" else ids
    if not person_ids:
        raise invalid("ids", "no_contacts")
    people = await _people(conn, ctx, person_ids)
    open_drafts = await _open_drafts(conn, ctx, person_ids, [])
    seen: set[str] = set()
    chosen: set[UUID] = set()
    out: list[Recipient] = []
    for person_id in person_ids:
        person = people[person_id]
        email = normalize_email(person["email"]) if person["email"] else None
        reason: str | None = None
        if person_id in chosen:
            reason = "duplicate_in_batch"
        chosen.add(person_id)
        if reason is None:
            reason = await batch_draft_skip_reason(conn, settings, ctx.org.id, person_id)
        if reason is None and person_id in open_drafts:
            reason = "open_draft_exists"
        if reason is None and email in seen:
            reason = "duplicate_in_batch"
        if reason is None:
            seen.add(email or "")
        out.append(Recipient(person_id, person, email, reason))
    return out


def present_recipient(recipient: Recipient) -> dict[str, Any]:
    person = recipient.person
    name = " ".join(p for p in (person["first_name"], person["last_name"]) if p)
    return {
        "person": {"id": str(recipient.person_id), "name": name or None},
        "to": recipient.email,
        "skip_reason": recipient.reason,
    }


async def create_preview(
    conn: Connection, ctx: OrgContext, settings: Settings, request: PreviewRequest
) -> UUID:
    """Make the batch in `preview`: the recipients and their emails. Returns its id."""
    text = await _text(conn, ctx, request)
    chosen_recipients = await recipients(conn, ctx, settings, request)
    name = " ".join((request.name or "").split())[:NAME_LIMIT] or default_name(ctx)
    organization = await organization_values(conn, ctx)

    cur = await conn.execute(
        "insert into outreach_batches (organization_id, name, template_id, subject, body,"
        " source, saved_view_id, created_by_user_id, updated_by_user_id)"
        " values (%s, %s, %s, %s, %s, %s, %s, %s, %s) returning id",
        (
            ctx.org.id,
            name,
            text.template_id,
            text.subject[:SUBJECT_LIMIT],
            text.body[:BODY_LIMIT],
            "saved_view" if request.saved_view_id else "selection",
            request.saved_view_id,
            ctx.user.id,
            ctx.user.id,
        ),
    )
    batch = await cur.fetchone()
    assert batch is not None  # noqa: S101 - insert ... returning
    batch_id: UUID = batch["id"]

    rows: list[tuple[Any, ...]] = []
    for position, recipient in enumerate(chosen_recipients):
        person_id, person, email, reason = (
            recipient.person_id,
            recipient.person,
            recipient.email,
            recipient.reason,
        )
        rendered: dict[str, Any] = {
            "subject": None,
            "body_text": None,
            "missing_subject": [],
            "missing_body": [],
        }
        if reason is None:
            rendered = await _render(conn, ctx, text, person, organization)
            if _missing(rendered):
                reason = "missing_variable"
        rows.append(
            (
                ctx.org.id,
                batch_id,
                person_id,
                position,
                email,
                rendered["subject"],
                rendered["body_text"],
                rendered["missing_subject"],
                rendered["missing_body"],
                reason,
                "skipped" if reason in RULE_REASONS else "pending",
                ctx.user.id,
                ctx.user.id,
            )
        )
    async with conn.cursor() as items:
        await items.executemany(
            "insert into outreach_batch_items (organization_id, batch_id, person_id, position,"
            " to_email, subject, body_text, missing_subject, missing_body, skip_reason,"
            " status, created_by_user_id, updated_by_user_id)"
            " values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            rows,
        )
    counts = await store_counts(conn, ctx.org.id, batch_id)
    await log_audit(
        conn,
        ctx,
        "outreach_batch.created",
        target=(BATCH, batch_id),
        metadata={
            "batch_id": str(batch_id),
            "source": "saved_view" if request.saved_view_id else "selection",
            "recipients": counts["included"],
            "skipped": counts["skipped"],
        },
    )
    return batch_id


def default_name(ctx: OrgContext) -> str:
    """ "Utskick 2026-12-12" (the organization's local date)."""
    return f"Utskick {clock.today(ZoneInfo(ctx.org.time_zone)).isoformat()}"


# --- reading ----------------------------------------------------------------------------


async def _counts(conn: Connection, org_id: UUID, batch_id: UUID) -> dict[str, int]:
    cur = await conn.execute(
        "select"
        " count(*) filter (where skip_reason is null or skip_reason = 'missing_variable')"
        "   as included,"
        " count(*) filter (where status = 'skipped') as skipped,"
        " count(*) filter (where skip_reason = 'missing_variable') as missing,"
        " count(*) filter (where status = 'created') as created,"
        " count(*) filter (where status = 'failed') as failed,"
        " count(*) filter (where status in ('pending', 'creating') and skip_reason is null)"
        "   as pending"
        " from outreach_batch_items where organization_id = %s and batch_id = %s",
        (org_id, batch_id),
    )
    row = await cur.fetchone()
    assert row is not None  # noqa: S101 - an aggregate
    return {key: int(value) for key, value in row.items()}


async def store_counts(conn: Connection, org_id: UUID, batch_id: UUID) -> dict[str, int]:
    counts = await _counts(conn, org_id, batch_id)
    await conn.execute(
        "update outreach_batches set counts = %s where organization_id = %s and id = %s",
        (Jsonb(counts), org_id, batch_id),
    )
    return counts


_LIVE = (
    "select * from outreach_batches where organization_id = %s and id = %s and deleted_at is null"
)
_LOCKED = _LIVE + " for update"


async def live_batch(
    conn: Connection, ctx: OrgContext, batch_id: UUID, *, lock: bool = False
) -> dict[str, Any]:
    cur = await conn.execute(
        _LOCKED if lock else _LIVE,
        (ctx.org.id, batch_id),
    )
    row = await cur.fetchone()
    if row is None:
        raise ApiError(404, "not_found")
    return dict(row)


def _own(ctx: OrgContext, batch: dict[str, Any]) -> None:
    """Changing a batch is for the member whose mailbox its drafts go to."""
    if batch["created_by_user_id"] != ctx.user.id:
        raise ApiError(403, "forbidden", details={"reason": "not_batch_owner"})


def present_batch(ctx: OrgContext, batch: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(batch["id"]),
        "name": batch["name"],
        "status": batch["status"],
        "source": batch["source"],
        "template_id": str(batch["template_id"]) if batch["template_id"] else None,
        "saved_view_id": str(batch["saved_view_id"]) if batch["saved_view_id"] else None,
        "subject": batch["subject"],
        "body": batch["body"],
        "counts": batch["counts"],
        "created_by": {
            "id": str(batch["created_by_user_id"]),
            "name": batch.get("created_by_name"),
        },
        "is_mine": batch["created_by_user_id"] == ctx.user.id,
        "created_at": batch["created_at"].isoformat(),
        "started_at": batch["started_at"].isoformat() if batch["started_at"] else None,
        "finished_at": batch["finished_at"].isoformat() if batch["finished_at"] else None,
    }


async def list_batches(conn: Connection, ctx: OrgContext, *, mine: bool) -> list[dict[str, Any]]:
    cur = await conn.execute(
        "select b.*, u.display_name as created_by_name from outreach_batches b"
        " join users u on u.id = b.created_by_user_id"
        " where b.organization_id = %s and b.deleted_at is null"
        " and (not %s or b.created_by_user_id = %s)"
        " order by b.created_at desc, b.id desc limit %s",
        (ctx.org.id, mine, ctx.user.id, LIST_LIMIT),
    )
    return [present_batch(ctx, dict(row)) for row in await cur.fetchall()]


_ITEMS = """
select i.*, p.first_name, p.last_name, p.deleted_at as person_deleted_at,
       d.status as draft_status, d.web_link, d.sent_at,
       exists (select 1 from outreach_events r where r.organization_id = i.organization_id
               and r.contact_id = i.person_id and r.type = 'reply' and r.voided_at is null
               and d.sent_at is not null and r.occurred_at >= d.sent_at) as replied,
       (select min(f.due_date) from follow_ups f where f.organization_id = i.organization_id
               and f.contact_id = i.person_id and f.status = 'open') as follow_up_due
  from outreach_batch_items i
  join people p on p.organization_id = i.organization_id and p.id = i.person_id
  left join email_drafts d on d.organization_id = i.organization_id
       and d.id = i.email_draft_id and d.deleted_at is null
 where i.organization_id = %s and i.batch_id = %s
 order by i.position
"""


def present_item(ctx: OrgContext, batch: dict[str, Any], item: dict[str, Any]) -> dict[str, Any]:
    mine = batch["created_by_user_id"] == ctx.user.id
    name = " ".join(p for p in (item["first_name"], item["last_name"]) if p)
    return {
        "id": str(item["id"]),
        "person": {"id": str(item["person_id"]), "name": name or None},
        "to": item["to_email"],
        "subject": item["subject_override"] or item["subject"],
        "body_text": item["body_override"] or item["body_text"],
        "subject_overridden": item["subject_override"] is not None,
        "body_overridden": item["body_override"] is not None,
        "missing": _missing(item),
        "excluded": item["excluded"],
        "skip_reason": item["skip_reason"],
        "status": item["status"],
        "error": item["error"],
        "attempts": item["attempts"],
        # The draft's id, fixed with the item (#74's idempotency key).
        "draft_id": str(item["email_draft_id"]),
        "draft": (
            {
                "id": str(item["email_draft_id"]),
                "status": item["draft_status"],
                "sent_at": item["sent_at"].isoformat() if item["sent_at"] else None,
                "replied": item["replied"],
                # The link opens the member's own mailbox: only for them.
                "url": item["web_link"] if mine else None,
            }
            if item["draft_status"] is not None
            else None
        ),
        "follow_up_due": item["follow_up_due"].isoformat() if item["follow_up_due"] else None,
    }


async def batch_detail(conn: Connection, ctx: OrgContext, batch_id: UUID) -> dict[str, Any]:
    cur = await conn.execute(
        "select b.*, u.display_name as created_by_name from outreach_batches b"
        " join users u on u.id = b.created_by_user_id"
        " where b.organization_id = %s and b.id = %s and b.deleted_at is null",
        (ctx.org.id, batch_id),
    )
    batch = await cur.fetchone()
    if batch is None:
        raise ApiError(404, "not_found")
    cur = await conn.execute(_ITEMS, (ctx.org.id, batch_id))
    items = [present_item(ctx, batch, dict(row)) for row in await cur.fetchall()]
    return {**present_batch(ctx, dict(batch)), "items": items}


# --- the member's edits -----------------------------------------------------------------

_UNSET: Any = object()


@dataclass(frozen=True)
class ItemChanges:
    """Only the fields given change. An empty override ("" or None) removes it."""

    subject_override: str | None = _UNSET
    body_override: str | None = _UNSET
    excluded: bool | None = None


async def _item(conn: Connection, ctx: OrgContext, batch_id: UUID, item_id: UUID) -> dict[str, Any]:
    cur = await conn.execute(
        "select * from outreach_batch_items where organization_id = %s and batch_id = %s"
        " and id = %s for update",
        (ctx.org.id, batch_id, item_id),
    )
    row = await cur.fetchone()
    if row is None:
        raise ApiError(404, "not_found")
    return dict(row)


async def rule_reason(
    conn: Connection,
    ctx: OrgContext,
    settings: Settings,
    item: dict[str, Any],
    *,
    others: list[str] | None = None,
    own_drafts: list[UUID] | None = None,
) -> str | None:
    """Why the contact is out now (the skip rules), or None. `others`: the addresses of the
    batch's other included items; `own_drafts`: the batch's draft ids, which never count
    as an open draft to the contact."""
    reason = await batch_draft_skip_reason(conn, settings, ctx.org.id, item["person_id"])
    if reason is not None:
        return reason
    if item["person_id"] in await _open_drafts(
        conn, ctx, [item["person_id"]], own_drafts or [item["email_draft_id"]]
    ):
        return "open_draft_exists"
    if others is not None and item["to_email"] in others:
        return "duplicate_in_batch"
    return None


async def _included_addresses(
    conn: Connection, org_id: UUID, batch_id: UUID, except_item: UUID
) -> list[str]:
    cur = await conn.execute(
        "select to_email from outreach_batch_items where organization_id = %s"
        " and batch_id = %s and id <> %s and to_email is not null"
        " and (skip_reason is null or skip_reason = 'missing_variable')",
        (org_id, batch_id, except_item),
    )
    return [row["to_email"] for row in await cur.fetchall()]


def _clean_override(field: str, value: str | None, limit: int) -> str | None:
    if value is None:
        return None
    cleaned = " ".join(value.split()) if field == "subject_override" else value.strip("\n")
    if not cleaned.strip():
        return None
    if len(cleaned) > limit:
        raise invalid(field, "too_long")
    return cleaned


async def update_item(
    conn: Connection,
    ctx: OrgContext,
    settings: Settings,
    batch_id: UUID,
    item_id: UUID,
    changes: ItemChanges,
) -> dict[str, Any]:
    """ "Redigera för den här personen" and "Uteslut"/"Ta med", while the batch is in
    preview. A contact a skip rule leaves out cannot be taken back in."""
    batch = await live_batch(conn, ctx, batch_id, lock=True)
    _own(ctx, batch)
    if batch["status"] != "preview":
        raise ApiError(409, "batch_not_editable")
    item = await _item(conn, ctx, batch_id, item_id)
    if item["skip_reason"] in RULE_REASONS:
        raise ApiError(409, "item_skipped", details={"skip_reason": item["skip_reason"]})
    values: dict[str, Any] = {}
    if changes.subject_override is not _UNSET:
        values["subject_override"] = _clean_override(
            "subject_override", changes.subject_override, SUBJECT_LIMIT
        )
    if changes.body_override is not _UNSET:
        values["body_override"] = _clean_override(
            "body_override", changes.body_override, BODY_LIMIT
        )
    if changes.excluded is not None:
        values["excluded"] = changes.excluded
    merged = {**item, **values}
    reason: str | None
    if merged["excluded"]:
        reason = "excluded_by_user"
    else:
        others = await _included_addresses(conn, ctx.org.id, batch_id, item_id)
        reason = await rule_reason(conn, ctx, settings, merged, others=others)
        if reason is None and _missing(merged):
            reason = "missing_variable"
    values["skip_reason"] = reason
    values["status"] = "skipped" if reason in (*RULE_REASONS, "excluded_by_user") else "pending"
    await conn.execute(
        "update outreach_batch_items set subject_override = %s, body_override = %s,"
        " excluded = %s, skip_reason = %s, status = %s, updated_by_user_id = %s"
        " where organization_id = %s and id = %s",
        (
            values.get("subject_override", item["subject_override"]),
            values.get("body_override", item["body_override"]),
            values.get("excluded", item["excluded"]),
            reason,
            values["status"],
            ctx.user.id,
            ctx.org.id,
            item_id,
        ),
    )
    await store_counts(conn, ctx.org.id, batch_id)
    await log_audit(
        conn,
        ctx,
        "outreach_batch.item_updated",
        target=(ITEM, item_id),
        metadata={
            "batch_id": str(batch_id),
            "excluded": values.get("excluded", item["excluded"]),
            "subject_overridden": values.get("subject_override", item["subject_override"])
            is not None,
            "body_overridden": values.get("body_override", item["body_override"]) is not None,
        },
    )
    cur = await conn.execute(
        _ITEMS.replace("order by", "and i.id = %s order by"), (ctx.org.id, batch_id, item_id)
    )
    row = await cur.fetchone()
    assert row is not None  # noqa: S101 - updated above
    return present_item(ctx, batch, dict(row))


# --- start, cancel, retry, delete -------------------------------------------------------


async def drafts_today(conn: Connection, ctx: OrgContext) -> int:
    """The member's batch drafts today (the organization's local day), with the ones
    still waiting in a running batch: what the daily cap counts."""
    zone = ZoneInfo(ctx.org.time_zone)
    day_start = datetime.combine(clock.today(zone), time(), tzinfo=zone)
    cur = await conn.execute(
        "select count(*) as n from outreach_batch_items i join outreach_batches b"
        " on b.organization_id = i.organization_id and b.id = i.batch_id"
        " where i.organization_id = %s and b.created_by_user_id = %s"
        " and b.started_at >= %s and i.skip_reason is null"
        " and i.status in ('pending', 'creating', 'created')",
        (ctx.org.id, ctx.user.id, day_start),
    )
    row = await cur.fetchone()
    return int(row["n"]) if row else 0


async def _check_cap(conn: Connection, ctx: OrgContext, adding: int) -> None:
    cap = (await outreach_settings(conn, ctx)).batch_daily_draft_cap
    used = await drafts_today(conn, ctx)
    if used + adding > cap:
        # "Du har nått dagens gräns för utkast ({n}). Försök igen i morgon."
        raise ApiError(409, "batch_daily_cap", details={"cap": cap, "used": used})


async def _revalidate(
    conn: Connection, ctx: OrgContext, settings: Settings, batch_id: UUID
) -> None:
    """The skip rules again: a contact may have been marked "Kontakta inte", suppressed or
    written to since the preview."""
    cur = await conn.execute(
        "select * from outreach_batch_items where organization_id = %s and batch_id = %s"
        " and skip_reason is null and status = 'pending' order by position for update",
        (ctx.org.id, batch_id),
    )
    items = [dict(row) for row in await cur.fetchall()]
    own = [item["email_draft_id"] for item in items]
    seen: list[str] = []
    for item in items:
        reason = await rule_reason(conn, ctx, settings, item, others=seen, own_drafts=own)
        if reason is None:
            seen.append(item["to_email"])
            continue
        await conn.execute(
            "update outreach_batch_items set skip_reason = %s, status = 'skipped',"
            " updated_by_user_id = %s where organization_id = %s and id = %s",
            (reason, ctx.user.id, ctx.org.id, item["id"]),
        )


async def start(
    conn: Connection, ctx: OrgContext, settings: Settings, batch_id: UUID
) -> dict[str, Any]:
    """ "Skapa {n} utkast": check everything again and queue the batch. The caller
    enqueues the job after the commit."""
    batch = await live_batch(conn, ctx, batch_id, lock=True)
    _own(ctx, batch)
    if batch["status"] != "preview":
        raise ApiError(409, "batch_not_editable")
    mailbox = await mail_drafts.linked_mailbox(conn, ctx)
    counts = await _counts(conn, ctx.org.id, batch_id)
    if counts["missing"]:
        raise ApiError(409, "batch_incomplete", details={"missing": counts["missing"]})
    await _revalidate(conn, ctx, settings, batch_id)
    counts = await _counts(conn, ctx.org.id, batch_id)
    if not counts["pending"]:
        raise ApiError(409, "batch_empty")
    await _check_cap(conn, ctx, counts["pending"])
    await conn.execute(
        "update outreach_batches set status = 'queued', started_at = now(),"
        " mail_account_id = %s, updated_by_user_id = %s where organization_id = %s and id = %s",
        (mailbox["id"], ctx.user.id, ctx.org.id, batch_id),
    )
    counts = await store_counts(conn, ctx.org.id, batch_id)
    await log_audit(
        conn,
        ctx,
        "outreach_batch.started",
        target=(BATCH, batch_id),
        metadata={"batch_id": str(batch_id), "drafts": counts["pending"]},
    )
    return await live_batch(conn, ctx, batch_id)


async def cancel(conn: Connection, ctx: OrgContext, batch_id: UUID) -> dict[str, Any]:
    """ "Avbryt": the items not yet made are left out. Drafts already in Outlook stay
    there; the member may delete them."""
    batch = await live_batch(conn, ctx, batch_id, lock=True)
    _own(ctx, batch)
    if batch["status"] not in ACTIVE:
        raise ApiError(409, "batch_not_running")
    await conn.execute(
        "update outreach_batch_items set status = 'skipped', skip_reason = 'cancelled',"
        " next_attempt_at = null, updated_by_user_id = %s"
        " where organization_id = %s and batch_id = %s and status = 'pending'"
        " and skip_reason is null",
        (ctx.user.id, ctx.org.id, batch_id),
    )
    await conn.execute(
        "update outreach_batches set status = 'cancelled', finished_at = now(),"
        " updated_by_user_id = %s where organization_id = %s and id = %s",
        (ctx.user.id, ctx.org.id, batch_id),
    )
    counts = await store_counts(conn, ctx.org.id, batch_id)
    await log_audit(
        conn,
        ctx,
        "outreach_batch.cancelled",
        target=(BATCH, batch_id),
        metadata={"batch_id": str(batch_id), "created": counts["created"]},
    )
    return await live_batch(conn, ctx, batch_id)


async def retry_failed(conn: Connection, ctx: OrgContext, batch_id: UUID) -> dict[str, Any]:
    """ "Försök igen": the failed items once more (after "Anslut Outlook igen", say).
    Drafts that were made are never made again."""
    batch = await live_batch(conn, ctx, batch_id, lock=True)
    _own(ctx, batch)
    if batch["status"] != "completed_with_errors":
        raise ApiError(409, "batch_not_retryable")
    mailbox = await mail_drafts.linked_mailbox(conn, ctx)
    counts = await _counts(conn, ctx.org.id, batch_id)
    if not counts["failed"]:
        raise ApiError(409, "batch_not_retryable")
    await _check_cap(conn, ctx, counts["failed"])
    await conn.execute(
        "update outreach_batch_items set status = 'pending', attempts = 0, error = null,"
        " next_attempt_at = null, updated_by_user_id = %s"
        " where organization_id = %s and batch_id = %s and status = 'failed'",
        (ctx.user.id, ctx.org.id, batch_id),
    )
    await conn.execute(
        "update outreach_batches set status = 'queued', finished_at = null,"
        " mail_account_id = %s, updated_by_user_id = %s where organization_id = %s and id = %s",
        (mailbox["id"], ctx.user.id, ctx.org.id, batch_id),
    )
    await store_counts(conn, ctx.org.id, batch_id)
    await log_audit(
        conn,
        ctx,
        "outreach_batch.retried",
        target=(BATCH, batch_id),
        metadata={"batch_id": str(batch_id), "drafts": counts["failed"]},
    )
    return await live_batch(conn, ctx, batch_id)


async def delete(conn: Connection, ctx: OrgContext, batch_id: UUID) -> None:
    """Only a batch still in preview: one that made drafts is the history of what was
    prepared."""
    batch = await live_batch(conn, ctx, batch_id, lock=True)
    _own(ctx, batch)
    if batch["status"] != "preview":
        raise ApiError(409, "batch_not_deletable")
    await conn.execute(
        "update outreach_batches set deleted_at = now(), deleted_by_user_id = %s,"
        " updated_by_user_id = %s where organization_id = %s and id = %s",
        (ctx.user.id, ctx.user.id, ctx.org.id, batch_id),
    )
    await conn.execute(
        "update outreach_batch_items set deleted_at = now(), deleted_by_user_id = %s,"
        " updated_by_user_id = %s where organization_id = %s and batch_id = %s",
        (ctx.user.id, ctx.user.id, ctx.org.id, batch_id),
    )
    await log_audit(
        conn,
        ctx,
        "outreach_batch.deleted",
        target=(BATCH, batch_id),
        metadata={"batch_id": str(batch_id)},
    )


def job_id(batch_id: UUID) -> str:
    """A fresh job id per start or retry (arq keeps finished ids for a while)."""
    return f"outreach-batch:{batch_id}:{int(clock.now().timestamp() * 1000)}"


def stalled_before(now: datetime | None = None) -> datetime:
    return (now or clock.now()) - timedelta(minutes=5)
