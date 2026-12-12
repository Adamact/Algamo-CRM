"""Contact persons (Kontaktpersoner, #36): validation, create, read, edit, e-mail addresses,
tags, delete/restore and `find_person_by_email`.

A person needs a first name, a last name or at least one e-mail address. E-mail addresses
are unique per organization (case-insensitive, stored lowercased); a person with addresses
has exactly one primary. Nothing here sends or drafts e-mail (R1).

Errors are codes (R5): 422 `invalid_field` `{field, reason}`, 422 `invalid_option`,
422 `person_needs_name_or_email`, 409 `email_taken` `{person_id}` and 409
`email_taken_deleted` `{restore_candidate_id}`.
"""

import re
from collections.abc import Collection, Mapping, Sequence
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any
from uuid import UUID

from crm.auth.permissions import permissions_for
from crm.core.config import get_settings
from crm.core.errors import ApiError
from crm.core.text import normalize_email
from crm.domain.contact_fields import FieldInvalid, normalize_phone, phone_display
from crm.entities import soft_delete as trash
from crm.entities.ownership import can_own_records
from crm.gdpr.email_hash import SuppressionKeyMissing
from crm.gdpr.suppression import is_suppressed
from crm.kunder import custom_fields, duplicates, events, person_entity
from crm.kunder.conflicts import FieldChange, update_fields
from crm.kunder.options import assert_active_option, get_options
from crm.kunder.presenting import audit_fields, user_names
from crm.kunder.tags import set_link
from crm.privacy import DATA_SOURCES
from crm.privacy.activity import touch_contact_activity
from crm.privacy.settings import privacy_settings
from crm.tenant.context import OrgContext
from crm.tenant.scoped import fetch_one_scoped, insert_scoped, update_scoped
from crm.tenant.tx import Connection

if TYPE_CHECKING:
    from crm.newsletter.status import Summary

TABLE = person_entity.TABLE
ENTITY = person_entity.ENTITY

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s.]+$")
LINKEDIN_RE = re.compile(r"^https://(?:www\.|[a-z]{2}\.)?linkedin\.com/in/[^\s/?#]+/?$")
LANGUAGES = ("sv", "en")
EMAIL_LABELS = ("work", "personal")
TEXT_LIMITS = {"first_name": 100, "last_name": 100, "job_title": 200, "description": 10_000}
EDITABLE = (
    "first_name",
    "last_name",
    "job_title",
    "company_id",
    "linkedin_url",
    "phone",
    "mobile_phone",
    "outreach_status",
    "preferred_language",
    "description",
    "owner_user_id",
)


def invalid(field: str, reason: str = "invalid") -> ApiError:
    return ApiError(422, "invalid_field", details={"field": field, "reason": reason})


def _text(field: str, value: Any, limit: int) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise invalid(field)
    text = " ".join(value.split()) if field != "description" else value.strip()
    if len(text) > limit:
        raise invalid(field, "too_long")
    return text or None


def _uuid(field: str, value: Any) -> UUID | None:
    if value is None or value == "":
        return None
    try:
        return value if isinstance(value, UUID) else UUID(str(value))
    except ValueError:
        raise invalid(field) from None


def clean_email(value: Any) -> str:
    """Trimmed and lowercased, or 422 `invalid_field` (UI: "Ogiltig e-postadress")."""
    if not isinstance(value, str):
        raise invalid("email")
    email = normalize_email(value)
    if len(email) > 320 or not EMAIL_RE.fullmatch(email):
        raise invalid("email")
    return email


def clean_linkedin(value: Any) -> str | None:
    text = _text("linkedin_url", value, 500)
    if text is None:
        return None
    if "://" not in text:
        text = f"https://{text}"
    text = text.replace("http://", "https://", 1)
    if not LINKEDIN_RE.fullmatch(text.lower()):
        raise invalid("linkedin_url")
    return text


async def _live_company(conn: Connection, ctx: OrgContext, company_id: UUID) -> None:
    cur = await conn.execute(
        "select 1 from companies where organization_id = %s and id = %s and deleted_at is null",
        (ctx.org.id, company_id),
    )
    if await cur.fetchone() is None:
        raise invalid("company_id", "not_found")


async def clean(conn: Connection, ctx: OrgContext, values: Mapping[str, Any]) -> dict[str, Any]:
    """Validated, normalized values for the given fields (others are left out)."""
    unknown = set(values) - set(EDITABLE)
    if unknown:
        raise invalid(sorted(unknown)[0], "unknown")
    out: dict[str, Any] = {}
    try:
        for field, value in values.items():
            if field in TEXT_LIMITS:
                out[field] = _text(field, value, TEXT_LIMITS[field])
            elif field == "company_id":
                company = _uuid("company_id", value)
                if company is not None:
                    await _live_company(conn, ctx, company)
                out["company_id"] = company
            elif field == "linkedin_url":
                out["linkedin_url"] = clean_linkedin(value)
            elif field in ("phone", "mobile_phone"):
                out[field] = normalize_phone(_text(field, value, 40))
            elif field == "outreach_status":
                status = _text(field, value, 63)
                if status is None:
                    raise invalid("outreach_status", "required")
                await assert_active_option(conn, ctx.org.id, "person", field, status)
                out[field] = status
            elif field == "preferred_language":
                if value not in LANGUAGES:
                    raise invalid("preferred_language")
                out[field] = value
            elif field == "owner_user_id":
                owner = _uuid("owner_user_id", value)
                if owner is not None and not await can_own_records(conn, ctx, owner):
                    raise ApiError(422, "owner_not_assignable")
                out["owner_user_id"] = owner
    except FieldInvalid as error:
        raise invalid(error.reason) from None
    return out


async def default_status(conn: Connection, ctx: OrgContext) -> str:
    options = [
        o
        for o in await get_options(conn, ctx.org.id, "person", "outreach_status")
        if o["is_active"]
    ]
    if not options:
        raise ApiError(422, "invalid_option", details={"field": "outreach_status"})
    return next((o["value"] for o in options if o["is_default"]), options[0]["value"])


# --- e-mail addresses ------------------------------------------------------------------


async def find_person_by_email(
    conn: Connection, ctx: OrgContext, email: str
) -> dict[str, Any] | None:
    """The person in this organization with the address (case-insensitive), soft-deleted
    people included: `{"person_id", "email_id", "deleted"}`. For MAIL matching, FUP and IMP."""
    try:
        address = clean_email(email)
    except ApiError:
        return None
    cur = await conn.execute(
        "select e.id as email_id, p.id as person_id, p.deleted_at is not null as deleted"
        " from person_emails e join people p"
        " on p.id = e.person_id and p.organization_id = e.organization_id"
        " where e.organization_id = %s and e.email = %s and e.deleted_at is null",
        (ctx.org.id, address),
    )
    row = await cur.fetchone()
    return dict(row) if row else None


async def _email_free(
    conn: Connection, ctx: OrgContext, email: str, *, except_id: UUID | None = None
) -> None:
    # An erased person is not re-created by hand or through quick-add (#116). An admin
    # may lift the suppression with a reason and try again (#112); the address is the
    # caller's own input.
    if await is_suppressed(conn, get_settings(), ctx.org.id, email):
        raise ApiError(409, "email_suppressed", details={"email": email})
    match = await find_person_by_email(conn, ctx, email)
    if match is None or match["email_id"] == except_id:
        return
    if match["deleted"]:
        raise ApiError(
            409, "email_taken_deleted", details={"restore_candidate_id": str(match["person_id"])}
        )
    raise ApiError(409, "email_taken", details={"person_id": str(match["person_id"])})


async def _emails(conn: Connection, ctx: OrgContext, person_id: UUID) -> list[dict[str, Any]]:
    cur = await conn.execute(
        "select * from person_emails where organization_id = %s and person_id = %s"
        " and deleted_at is null order by is_primary desc, created_at, id",
        (ctx.org.id, person_id),
    )
    return [dict(row) for row in await cur.fetchall()]


async def _set_primary(conn: Connection, ctx: OrgContext, person_id: UUID, email_id: UUID) -> None:
    # Unset first: the partial unique index allows one primary per person at a time.
    await conn.execute(
        "update person_emails set is_primary = false, updated_by_user_id = %s"
        " where organization_id = %s and person_id = %s and is_primary and id <> %s"
        " and deleted_at is null",
        (ctx.user.id, ctx.org.id, person_id, email_id),
    )
    await conn.execute(
        "update person_emails set is_primary = true, updated_by_user_id = %s"
        " where organization_id = %s and id = %s and not is_primary",
        (ctx.user.id, ctx.org.id, email_id),
    )


async def add_email(
    conn: Connection,
    ctx: OrgContext,
    person_id: UUID,
    email: Any,
    *,
    label: str | None = None,
    is_primary: bool = False,
    creating: bool = False,
) -> dict[str, Any]:
    await live_person(conn, ctx, person_id)
    address = clean_email(email)
    if label is not None and label not in EMAIL_LABELS:
        raise invalid("label")
    await _email_free(conn, ctx, address)
    existing = await _emails(conn, ctx, person_id)
    row = dict(
        await insert_scoped(
            conn,
            ctx,
            "person_emails",
            {"person_id": person_id, "email": address, "label": label, "is_primary": False},
        )
    )
    # The first address becomes primary automatically.
    if is_primary or not existing:
        await _set_primary(conn, ctx, person_id, row["id"])
        row["is_primary"] = True
    if not creating:
        await events.emit_contact_emails_changed(
            conn, ctx, events.ContactEmailsChanged(ctx.org.id, person_id, added=(address,))
        )
    return row


async def _live_email(
    conn: Connection, ctx: OrgContext, person_id: UUID, email_id: UUID
) -> dict[str, Any]:
    cur = await conn.execute(
        "select * from person_emails where organization_id = %s and person_id = %s and id = %s"
        " and deleted_at is null",
        (ctx.org.id, person_id, email_id),
    )
    row = await cur.fetchone()
    if row is None:
        raise ApiError(404, "not_found")
    return dict(row)


async def update_email(
    conn: Connection,
    ctx: OrgContext,
    person_id: UUID,
    email_id: UUID,
    changes: Mapping[str, Any],
) -> None:
    await live_person(conn, ctx, person_id)
    await touch_contact_activity(conn, ctx.org.id, person_id)
    current = await _live_email(conn, ctx, person_id, email_id)
    values: dict[str, Any] = {}
    if "email" in changes:
        address = clean_email(changes["email"])
        if address != current["email"]:
            await _email_free(conn, ctx, address, except_id=email_id)
            values["email"] = address
    if "label" in changes:
        if changes["label"] is not None and changes["label"] not in EMAIL_LABELS:
            raise invalid("label")
        values["label"] = changes["label"]
    if values:
        await update_scoped(conn, ctx, "person_emails", email_id, values)
    if "email" in values:
        await events.emit_contact_emails_changed(
            conn,
            ctx,
            events.ContactEmailsChanged(
                ctx.org.id,
                person_id,
                added=(values["email"],),
                removed=(current["email"],),
                reason="email_changed",
            ),
        )
    if changes.get("is_primary") is True:
        await _set_primary(conn, ctx, person_id, email_id)
    elif changes.get("is_primary") is False and current["is_primary"]:
        # Exactly one primary: choose another address as primary instead.
        raise invalid("is_primary", "primary_required")


async def remove_email(conn: Connection, ctx: OrgContext, person_id: UUID, email_id: UUID) -> None:
    """Soft-delete the address; a removed primary hands over to the oldest remaining one."""
    person = await live_person(conn, ctx, person_id)
    current = await _live_email(conn, ctx, person_id, email_id)
    await conn.execute(
        "update person_emails set deleted_at = now(), deleted_by_user_id = %s,"
        " is_primary = false, updated_by_user_id = %s where organization_id = %s and id = %s",
        (ctx.user.id, ctx.user.id, ctx.org.id, email_id),
    )
    remaining = await _emails(conn, ctx, person_id)
    if not remaining and not (person["first_name"] or person["last_name"]):
        raise ApiError(422, "person_needs_name_or_email")
    if current["is_primary"] and remaining:
        oldest = min(remaining, key=lambda e: (e["created_at"], str(e["id"])))
        await _set_primary(conn, ctx, person_id, oldest["id"])
    await events.emit_contact_emails_changed(
        conn,
        ctx,
        events.ContactEmailsChanged(
            ctx.org.id, person_id, removed=(current["email"],), reason="email_removed"
        ),
    )


# --- people ----------------------------------------------------------------------------


async def live_person(
    conn: Connection, ctx: OrgContext, person_id: UUID, *, include_deleted: bool = False
) -> dict[str, Any]:
    """The person (404 unless they exist here; deleted ones only with `include_deleted`)."""
    row = await fetch_one_scoped(conn, ctx, TABLE, person_id, include_deleted=include_deleted)
    if row is None:
        raise ApiError(404, "not_found")
    return dict(row)


HARD_CONFLICTS = ("email_taken", "email_taken_deleted")


async def create_person(
    conn: Connection,
    ctx: OrgContext,
    values: Mapping[str, Any],
    emails: Sequence[Mapping[str, Any]] = (),
    *,
    acknowledged_duplicate_ids: Collection[UUID] | None = None,
    check_likely_duplicates: bool = True,
    provenance: tuple[str, str | None] | None = None,
) -> dict[str, Any]:
    """Create; likely duplicates (#42) must be acknowledged, hard ones are refused. The
    import (#60) passes `check_likely_duplicates=False` (its plan showed them already)
    and its `provenance` (data source, detail; #111), so the contact is created with them
    in one `created` history event."""
    data = dict(values)
    custom_raw = data.pop("custom_fields", None)
    if not data.get("outreach_status"):
        data["outreach_status"] = await default_status(conn, ctx)
    cleaned = await clean(conn, ctx, data)
    # GDPR (#111): the organization's default legal basis; collected_at defaults to now.
    cleaned["legal_basis"] = (await privacy_settings(conn, ctx)).default_legal_basis
    if provenance is not None:
        source, detail = provenance
        if source not in DATA_SOURCES:
            raise ValueError(f"unknown data source {source!r}")
        cleaned["data_source"] = source
        cleaned["data_source_detail"] = (detail or "").strip()[:500] or None
    addresses = [clean_email(e.get("email")) for e in emails]
    if len(set(addresses)) != len(addresses):
        raise invalid("email", "duplicate")
    if not (cleaned.get("first_name") or cleaned.get("last_name") or addresses):
        raise ApiError(422, "person_needs_name_or_email")
    probe = {**cleaned, "emails": addresses}
    try:
        for address in addresses:
            await _email_free(conn, ctx, address)
    except ApiError as error:
        if error.code in HARD_CONFLICTS:
            raise await duplicates.with_candidates(conn, ctx, error, "person", probe) from None
        raise
    seen = (
        await duplicates.assert_no_unacknowledged(
            conn, ctx, "person", probe, acknowledged_duplicate_ids
        )
        if check_likely_duplicates
        else []
    )
    cleaned |= await custom_fields.values_for_create(conn, ctx, ENTITY, custom_raw)
    row = dict(await insert_scoped(conn, ctx, TABLE, cleaned))
    await duplicates.log_created_despite(conn, ctx, ENTITY, row["id"], seen)
    wants_primary = [bool(e.get("is_primary")) for e in emails]
    primary_index = wants_primary.index(True) if any(wants_primary) else 0
    for index, entry in enumerate(emails):
        await add_email(
            conn,
            ctx,
            row["id"],
            addresses[index],
            label=entry.get("label"),
            is_primary=index == primary_index,
            creating=True,
        )
    if addresses:
        await events.emit_contact_emails_changed(
            conn,
            ctx,
            events.ContactEmailsChanged(
                ctx.org.id, row["id"], added=tuple(addresses), reason="created"
            ),
        )
    return row


async def _check_identity(conn: Connection, ctx: OrgContext, person_id: UUID) -> None:
    person = await live_person(conn, ctx, person_id)
    if not (person["first_name"] or person["last_name"]) and not await _emails(
        conn, ctx, person_id
    ):
        raise ApiError(422, "person_needs_name_or_email")


async def update_person_fields(
    conn: Connection,
    ctx: OrgContext,
    person_id: UUID,
    changes: Sequence[tuple[str, Any, Any]],
) -> dict[str, Any]:
    """Inline edit: `(field, expected, value)` per changed field (409 on a conflict). A
    status change also sets `outreach_status_changed_at`."""
    await touch_contact_activity(conn, ctx.org.id, person_id)
    custom, changes = custom_fields.split_custom(changes)
    if custom:  # cf_<key> fields (#47), each key on its own
        await custom_fields.apply_changes(conn, ctx, ENTITY, person_id, custom)
        if not changes:
            return await live_person(conn, ctx, person_id)
    current = await live_person(conn, ctx, person_id)
    cleaned = await clean(conn, ctx, {field: value for field, _, value in changes})
    field_changes = [FieldChange(field, expected, cleaned[field]) for field, expected, _ in changes]
    if "outreach_status" in cleaned and cleaned["outreach_status"] != current["outreach_status"]:
        field_changes.append(
            FieldChange(
                "outreach_status_changed_at",
                current["outreach_status_changed_at"],
                datetime.now(UTC),
            )
        )
    row = await update_fields(conn, ctx, TABLE, person_id, field_changes)
    await _check_identity(conn, ctx, person_id)
    return row


async def update_person_form(
    conn: Connection,
    ctx: OrgContext,
    person_id: UUID,
    values: Mapping[str, Any],
    expected_updated_at: datetime,
) -> dict[str, Any]:
    """Full-form save, guarded by `expected_updated_at` (409 `stale_write`)."""
    values = dict(values)
    custom_raw = values.pop("custom_fields", None)
    current = await live_person(conn, ctx, person_id)
    await touch_contact_activity(conn, ctx.org.id, person_id)
    cleaned = await clean(conn, ctx, values)
    if cleaned.get("outreach_status", current["outreach_status"]) != current["outreach_status"]:
        cleaned["outreach_status_changed_at"] = datetime.now(UTC)
    row = await update_scoped(
        conn, ctx, TABLE, person_id, cleaned, expected_updated_at=expected_updated_at
    )
    if row is None:
        raise ApiError(404, "not_found")
    await _check_identity(conn, ctx, person_id)
    if custom_raw is not None:
        await custom_fields.save_form_values(conn, ctx, ENTITY, person_id, custom_raw)
        return await live_person(conn, ctx, person_id)
    return dict(row)


async def delete_person(conn: Connection, ctx: OrgContext, person_id: UUID) -> None:
    """Soft delete; the person's e-mail rows stay, so the address finds them again (#42)."""
    if not await trash.soft_delete(conn, ctx, ENTITY, [person_id]):
        raise ApiError(404, "not_found")


async def restore_person(conn: Connection, ctx: OrgContext, person_id: UUID) -> None:
    # The person's company may be in the Papperskorg: restore only the person; the chip
    # then says "(borttaget)".
    result = await trash.restore(conn, ctx, ENTITY, [person_id], restore_parents=False)
    if person_id in result.restored:
        addresses = tuple(e["email"] for e in await _emails(conn, ctx, person_id))
        await events.emit_contact_emails_changed(
            conn,
            ctx,
            events.ContactEmailsChanged(ctx.org.id, person_id, added=addresses, reason="restored"),
        )
        return
    failure = result.failed.get(person_id)
    if failure is None:
        raise ApiError(404, "not_found")
    code = str(failure.get("code"))
    raise ApiError(403 if code == "forbidden" else 409, code, details=failure)


async def set_person_tag(
    conn: Connection, ctx: OrgContext, person_id: UUID, tag_id: UUID, *, present: bool
) -> bool:
    await live_person(conn, ctx, person_id)
    if present:
        cur = await conn.execute(
            "select 1 from tags where organization_id = %s and id = %s and deleted_at is null",
            (ctx.org.id, tag_id),
        )
        if await cur.fetchone() is None:
            raise ApiError(404, "not_found")
    return await set_link(conn, ctx, "person_tags", "person_id", person_id, tag_id, present=present)


# --- presenting ------------------------------------------------------------------------


async def present(
    conn: Connection, ctx: OrgContext, rows: Sequence[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    """API shape for rows, with e-mails, tags, companies and owners in five queries."""
    ids = [row["id"] for row in rows]
    names = await user_names(conn, rows)
    cur = await conn.execute(
        "select id, person_id, email, is_primary, label from person_emails"
        " where organization_id = %s and person_id = any(%s) and deleted_at is null"
        " order by is_primary desc, created_at, id",
        (ctx.org.id, ids),
    )
    emails: dict[UUID, list[dict[str, Any]]] = {}
    for e in await cur.fetchall():
        emails.setdefault(e["person_id"], []).append(
            {
                "id": str(e["id"]),
                "email": e["email"],
                "is_primary": e["is_primary"],
                "label": e["label"],
            }
        )
    cur = await conn.execute(
        "select l.person_id, t.id, t.name, t.color from person_tags l"
        " join tags t on t.id = l.tag_id and t.organization_id = l.organization_id"
        " where l.organization_id = %s and l.person_id = any(%s)"
        " and l.deleted_at is null and t.deleted_at is null order by t.name",
        (ctx.org.id, ids),
    )
    tags: dict[UUID, list[dict[str, Any]]] = {}
    for t in await cur.fetchall():
        tags.setdefault(t["person_id"], []).append(
            {"id": str(t["id"]), "name": t["name"], "color": t["color"]}
        )
    company_ids = list({row["company_id"] for row in rows if row["company_id"]})
    cur = await conn.execute(
        "select id, name, deleted_at is not null as deleted from companies"
        " where organization_id = %s and id = any(%s)",
        (ctx.org.id, company_ids),
    )
    companies = {
        c["id"]: {"id": str(c["id"]), "name": c["name"], "deleted": c["deleted"]}
        for c in await cur.fetchall()
    }
    owner_ids = list({row["owner_user_id"] for row in rows if row["owner_user_id"]})
    cur = await conn.execute(
        "select u.id, u.display_name, m.status, m.role from users u"
        " left join memberships m on m.user_id = u.id and m.organization_id = %s"
        " where u.id = any(%s)",
        (ctx.org.id, owner_ids),
    )
    owners = {
        o["id"]: {
            "id": str(o["id"]),
            "name": o["display_name"],
            "active": o["status"] == "active",
            "read_only": o["role"] is not None
            and "records.write" not in permissions_for(o["role"]),
        }
        for o in await cur.fetchall()
    }
    newsletter = await _newsletter_summaries(conn, ctx, ids)
    out = []
    for row in rows:
        person_emails = emails.get(row["id"], [])
        summary = newsletter.get(row["id"])
        name = " ".join(p for p in (row["first_name"], row["last_name"]) if p)
        primary = next((e["email"] for e in person_emails if e["is_primary"]), None)
        out.append(
            {
                "id": str(row["id"]),
                "display_name": name or primary or "",
                "first_name": row["first_name"],
                "last_name": row["last_name"],
                "job_title": row["job_title"],
                "company_id": str(row["company_id"]) if row["company_id"] else None,
                "company": companies.get(row["company_id"]),
                "linkedin_url": row["linkedin_url"],
                "phone": row["phone"],
                "phone_display": phone_display(row["phone"]),
                "mobile_phone": row["mobile_phone"],
                "mobile_phone_display": phone_display(row["mobile_phone"]),
                "outreach_status": row["outreach_status"],
                "outreach_status_changed_at": _iso(row["outreach_status_changed_at"]),
                "preferred_language": row["preferred_language"],
                "last_contacted_at": _iso(row["last_contacted_at"]),
                "last_reply_at": _iso(row["last_reply_at"]),
                # Nästa uppföljning (#93), a date.
                "next_follow_up_date": _iso(row["next_follow_up_date"]),
                "description": row["description"],
                # Privacy (#111): legal basis, source and "Kontakta inte".
                "legal_basis": row["legal_basis"],
                "legal_basis_note": row["legal_basis_note"],
                "data_source": row["data_source"],
                "data_source_detail": row["data_source_detail"],
                "collected_at": _iso(row["collected_at"]),
                "privacy_info_provided_at": _iso(row["privacy_info_provided_at"]),
                "do_not_contact": row["do_not_contact"],
                "objected_at": _iso(row["objected_at"]),
                "objection_note": row["objection_note"],
                "owner_user_id": str(row["owner_user_id"]) if row["owner_user_id"] else None,
                "owner": owners.get(row["owner_user_id"]),
                "emails": person_emails,
                "tags": tags.get(row["id"], []),
                # Nyhetsbrev (#139): the column's value and the chip (state, since);
                # None on a server without GDPR_SUPPRESSION_KEY.
                "newsletter_status": summary.status if summary else None,
                "newsletter": summary.as_json() if summary else None,
                "created_at": row["created_at"].isoformat(),
                "updated_at": row["updated_at"].isoformat(),
                **audit_fields(row, names),
            }
        )
    return await custom_fields.decorate(conn, ctx, ENTITY, rows, out)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


async def _newsletter_summaries(
    conn: Connection, ctx: OrgContext, ids: Sequence[UUID]
) -> dict[UUID, "Summary"]:
    """The contacts' newsletter status (#139); empty without GDPR_SUPPRESSION_KEY, so a
    misconfigured server still lists its contacts."""
    from crm.newsletter.status import summaries

    try:
        return await summaries(conn, get_settings(), ctx.org.id, ids)
    except SuppressionKeyMissing:
        return {}


async def list_people(
    conn: Connection,
    ctx: OrgContext,
    *,
    q: str | None,
    company_id: UUID | None,
    limit: int,
    offset: int,
) -> tuple[list[dict[str, Any]], int]:
    """Live people by last and first name; `q` matches name, job title or e-mail."""
    search = (q or "").strip()
    params: dict[str, Any] = {"org": ctx.org.id, "limit": limit, "offset": offset}
    where = "p.organization_id = %(org)s and p.deleted_at is null"
    if company_id is not None:
        where += " and p.company_id = %(company)s"
        params["company"] = company_id
    if search:
        where += (
            " and (f_unaccent(lower(concat_ws(' ', p.first_name, p.last_name)))"
            " like '%%' || f_unaccent(lower(%(q)s)) || '%%'"
            " or f_unaccent(lower(coalesce(p.job_title, '')))"
            " like '%%' || f_unaccent(lower(%(q)s)) || '%%'"
            " or exists (select 1 from person_emails e where e.person_id = p.id"
            " and e.organization_id = p.organization_id and e.deleted_at is null"
            " and e.email like lower(%(q)s) || '%%'))"
        )
        params["q"] = search
    cur = await conn.execute(
        f"select count(*) as n from people p where {where}",  # noqa: S608 - fixed fragments
        params,
    )
    total = await cur.fetchone()
    cur = await conn.execute(
        f"select p.* from people p where {where}"  # noqa: S608 - fixed fragments
        ' order by p.last_name collate "sv-SE-x-icu" nulls last,'
        ' p.first_name collate "sv-SE-x-icu" nulls last, p.id'
        " limit %(limit)s offset %(offset)s",
        params,
    )
    rows = await cur.fetchall()
    return await present(conn, ctx, rows), int(total["n"]) if total else 0
