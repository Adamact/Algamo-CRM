"""Companies (Företag, #34): validation, create, read, edit, delete/restore and tags.

Every value passes `clean` (the same rules for the form, inline edit and later the
import): trimmed text, organisationsnummer through crm.domain.org_number, phone in E.164,
domain without scheme or `www.`, Swedish postal codes as `NNN NN`, only the org's active
options, and an owner who may own records (#30).

Errors are codes (R5): 422 `invalid_field` `{field, reason}`, 422 `invalid_option`
`{field}`, 422 `personal_number_needs_confirmation`, 409 `org_number_taken`
`{company_id}` and 409 `org_number_deleted` `{restore_candidate_id}`.
"""

import re
from collections.abc import Collection, Mapping, Sequence
from datetime import datetime
from typing import Any
from uuid import UUID

import phonenumbers

from crm.auth.permissions import permissions_for
from crm.core.errors import ApiError
from crm.domain.contact_fields import (
    FieldInvalid,
    normalize_domain,
    normalize_phone,
    normalize_postal_code,
    normalize_url,
    phone_display,
)
from crm.domain.org_number import format_org_number, normalize_org_number, validate_org_number
from crm.entities import soft_delete as trash
from crm.entities.ownership import can_own_records
from crm.kunder import company_entity, custom_fields, duplicates, events
from crm.kunder.conflicts import FieldChange, update_fields
from crm.kunder.options import assert_active_option, get_options
from crm.kunder.presenting import audit_fields, user_names
from crm.kunder.tags import set_link
from crm.tenant.context import OrgContext
from crm.tenant.scoped import fetch_one_scoped, insert_scoped, update_scoped
from crm.tenant.tx import Connection

TABLE = company_entity.TABLE
ENTITY = company_entity.ENTITY

TEXT_LIMITS = {
    "lead_source_detail": 500,
    "address_line1": 200,
    "address_line2": 200,
    "city": 100,
    "description": 10_000,
}
OPTION_FIELDS = ("status", "industry", "lead_source")
# A company's LinkedIn page: linkedin.com (or a country subdomain) and a path.
COMPANY_LINKEDIN_RE = re.compile(r"^https://(?:www\.|[a-z]{2}\.)?linkedin\.com/[^\s]+$")
EDITABLE = (
    "name",
    "org_number",
    "domain",
    "website_url",
    "industry",
    "status",
    "lead_source",
    "lead_source_detail",
    "phone",
    "address_line1",
    "address_line2",
    "postal_code",
    "city",
    "country",
    "linkedin_url",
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
    text = value.strip()
    if len(text) > limit:
        raise invalid(field, "too_long")
    return text or None


async def check_org_number(
    conn: Connection,
    ctx: OrgContext,
    value: Any,
    *,
    confirm_personal_number: bool,
    company_id: UUID | None,
) -> str | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if not isinstance(value, str):
        raise invalid("org_number", "format")
    result = validate_org_number(value)
    if not result.ok:
        raise invalid("org_number", result.reason or "format")
    if result.kind == "personal_identity_number" and not confirm_personal_number:
        raise ApiError(422, "personal_number_needs_confirmation", details={"field": "org_number"})
    cur = await conn.execute(
        "select id, deleted_at from companies where organization_id = %s and org_number = %s"
        " and id is distinct from %s order by deleted_at nulls first, deleted_at desc",
        (ctx.org.id, result.value, company_id),
    )
    rows = await cur.fetchall()
    active = next((row for row in rows if row["deleted_at"] is None), None)
    if active is not None:
        raise ApiError(409, "org_number_taken", details={"company_id": str(active["id"])})
    if rows:
        raise ApiError(
            409, "org_number_deleted", details={"restore_candidate_id": str(rows[0]["id"])}
        )
    return result.value


async def clean(
    conn: Connection,
    ctx: OrgContext,
    values: Mapping[str, Any],
    *,
    confirm_personal_number: bool = False,
    company_id: UUID | None = None,
    country: str = "SE",
) -> dict[str, Any]:
    """Validated, normalized values for the given fields (others are left out)."""
    unknown = set(values) - set(EDITABLE)
    if unknown:
        raise invalid(sorted(unknown)[0], "unknown")
    out: dict[str, Any] = {}
    if "country" in values:
        code = values["country"]
        # A real ISO 3166 region ("XX" is not), as libphonenumber knows them.
        if not isinstance(code, str) or code.strip().upper() not in phonenumbers.SUPPORTED_REGIONS:
            raise invalid("country")
        out["country"] = code.strip().upper()
    country = out.get("country", country)
    try:
        for field, value in values.items():
            if field == "name":
                name = _text("name", value, 200)
                if name is None:
                    raise invalid("name", "required")
                out["name"] = name
            elif field == "org_number":
                out["org_number"] = await check_org_number(
                    conn,
                    ctx,
                    value,
                    confirm_personal_number=confirm_personal_number,
                    company_id=company_id,
                )
            elif field == "domain":
                out["domain"] = normalize_domain(_text("domain", value, 300))
            elif field == "website_url":
                out[field] = normalize_url(_text(field, value, 500), field)
            elif field == "linkedin_url":
                out[field] = normalize_url(_text(field, value, 500), field)
                # A LinkedIn page (company, school, showcase), not any https address.
                if out[field] is not None and not COMPANY_LINKEDIN_RE.match(out[field].lower()):
                    raise invalid("linkedin_url")
            elif field == "phone":
                out["phone"] = normalize_phone(_text("phone", value, 40), country)
            elif field == "postal_code":
                out["postal_code"] = normalize_postal_code(_text("postal_code", value, 20), country)
            elif field in OPTION_FIELDS:
                option = _text(field, value, 63)
                if option is None and field == "status":
                    raise invalid("status", "required")
                await assert_active_option(conn, ctx.org.id, "company", field, option)
                out[field] = option
            elif field == "owner_user_id":
                owner = _uuid("owner_user_id", value)
                if owner is not None and not await can_own_records(conn, ctx, owner):
                    raise ApiError(422, "owner_not_assignable")
                out["owner_user_id"] = owner
            elif field in TEXT_LIMITS:
                out[field] = _text(field, value, TEXT_LIMITS[field])
    except FieldInvalid as error:
        raise invalid(error.reason if error.reason in EDITABLE else "domain") from None
    return out


def _uuid(field: str, value: Any) -> UUID | None:
    if value is None:
        return None
    try:
        return value if isinstance(value, UUID) else UUID(str(value))
    except ValueError:
        raise invalid(field) from None


async def default_status(conn: Connection, ctx: OrgContext) -> str:
    options = [
        o for o in await get_options(conn, ctx.org.id, "company", "status") if o["is_active"]
    ]
    if not options:
        raise ApiError(422, "invalid_option", details={"field": "status"})
    return next((o["value"] for o in options if o["is_default"]), options[0]["value"])


HARD_CONFLICTS = ("org_number_taken", "org_number_deleted")


async def create_company(
    conn: Connection,
    ctx: OrgContext,
    values: Mapping[str, Any],
    *,
    confirm_personal_number: bool = False,
    acknowledged_duplicate_ids: Collection[UUID] | None = None,
    check_likely_duplicates: bool = True,
) -> dict[str, Any]:
    """Create; likely duplicates (#42) must be acknowledged, hard ones are refused. The
    import (#60) passes `check_likely_duplicates=False`: its plan showed them already."""
    data = dict(values)
    custom_raw = data.pop("custom_fields", None)
    if not data.get("status"):
        data["status"] = await default_status(conn, ctx)
    try:
        cleaned = await clean(conn, ctx, data, confirm_personal_number=confirm_personal_number)
    except ApiError as error:
        if error.code in HARD_CONFLICTS:
            raise await duplicates.with_candidates(conn, ctx, error, "company", data) from None
        raise
    if "name" not in cleaned:
        raise invalid("name", "required")
    # Domän is derived from Webbplats when left empty.
    if not cleaned.get("domain") and cleaned.get("website_url"):
        cleaned["domain"] = normalize_domain(cleaned["website_url"])
    seen = (
        await duplicates.assert_no_unacknowledged(
            conn, ctx, "company", cleaned, acknowledged_duplicate_ids
        )
        if check_likely_duplicates
        else []
    )
    cleaned |= await custom_fields.values_for_create(conn, ctx, ENTITY, custom_raw)
    row = dict(await insert_scoped(conn, ctx, TABLE, cleaned))
    await duplicates.log_created_despite(conn, ctx, ENTITY, row["id"], seen)
    await _domain_changed(conn, ctx, row["id"], None, row.get("domain"))
    return row


async def _domain_changed(
    conn: Connection, ctx: OrgContext, company_id: UUID, old: str | None, new: str | None
) -> None:
    await events.emit_company_domain_changed(
        conn, ctx, events.CompanyDomainChanged(ctx.org.id, company_id, old, new)
    )


async def live_company(
    conn: Connection, ctx: OrgContext, company_id: UUID, *, include_deleted: bool = False
) -> dict[str, Any]:
    """The company (404 unless it exists here; deleted ones only with `include_deleted`)."""
    row = await fetch_one_scoped(conn, ctx, TABLE, company_id, include_deleted=include_deleted)
    if row is None:
        raise ApiError(404, "not_found")
    return dict(row)


async def update_company_fields(
    conn: Connection,
    ctx: OrgContext,
    company_id: UUID,
    changes: Sequence[tuple[str, Any, Any]],
    *,
    confirm_personal_number: bool = False,
) -> dict[str, Any]:
    """Inline edit: `(field, expected, value)` per changed field (409 on a conflict)."""
    custom, changes = custom_fields.split_custom(changes)
    if custom:  # cf_<key> fields (#47), each key on its own
        await custom_fields.apply_changes(conn, ctx, ENTITY, company_id, custom)
        if not changes:
            return await live_company(conn, ctx, company_id)
    current = await live_company(conn, ctx, company_id)
    cleaned = await clean(
        conn,
        ctx,
        {field: value for field, _, value in changes},
        confirm_personal_number=confirm_personal_number,
        company_id=company_id,
        country=current["country"],
    )
    field_changes = []
    for field, expected, _ in changes:
        if field == "org_number" and isinstance(expected, str):
            expected = normalize_org_number(expected) or expected
        field_changes.append(FieldChange(field, expected, cleaned[field]))
    row = await update_fields(conn, ctx, TABLE, company_id, field_changes)
    await _domain_changed(conn, ctx, company_id, current["domain"], row.get("domain"))
    return row


async def update_company_form(
    conn: Connection,
    ctx: OrgContext,
    company_id: UUID,
    values: Mapping[str, Any],
    expected_updated_at: datetime,
    *,
    confirm_personal_number: bool = False,
) -> dict[str, Any]:
    """Full-form save, guarded by `expected_updated_at` (409 `stale_write`)."""
    values = dict(values)
    custom_raw = values.pop("custom_fields", None)
    current = await live_company(conn, ctx, company_id)
    cleaned = await clean(
        conn,
        ctx,
        values,
        confirm_personal_number=confirm_personal_number,
        company_id=company_id,
        country=values.get("country") or current["country"],
    )
    row = await update_scoped(
        conn, ctx, TABLE, company_id, cleaned, expected_updated_at=expected_updated_at
    )
    if row is None:
        raise ApiError(404, "not_found")
    await _domain_changed(conn, ctx, company_id, current["domain"], row["domain"])
    if custom_raw is not None:
        await custom_fields.save_form_values(conn, ctx, ENTITY, company_id, custom_raw)
        return await live_company(conn, ctx, company_id)
    return dict(row)


async def delete_company(conn: Connection, ctx: OrgContext, company_id: UUID) -> None:
    """Soft delete; contacts and deals of the company are left as they are."""
    if not await trash.soft_delete(conn, ctx, ENTITY, [company_id]):
        raise ApiError(404, "not_found")


async def restore_company(conn: Connection, ctx: OrgContext, company_id: UUID) -> None:
    result = await trash.restore(conn, ctx, ENTITY, [company_id])
    if company_id in result.restored:
        restored = await live_company(conn, ctx, company_id)
        await _domain_changed(conn, ctx, company_id, None, restored["domain"])
        return
    failure = result.failed.get(company_id)
    if failure is None:
        raise ApiError(404, "not_found")
    code = str(failure.get("code"))
    raise ApiError(403 if code == "forbidden" else 409, code, details=failure)


async def _live_tag(conn: Connection, ctx: OrgContext, tag_id: UUID) -> None:
    cur = await conn.execute(
        "select 1 from tags where organization_id = %s and id = %s and deleted_at is null",
        (ctx.org.id, tag_id),
    )
    if await cur.fetchone() is None:
        raise ApiError(404, "not_found")


async def set_company_tag(
    conn: Connection, ctx: OrgContext, company_id: UUID, tag_id: UUID, *, present: bool
) -> bool:
    await live_company(conn, ctx, company_id)
    if present:
        await _live_tag(conn, ctx, tag_id)
    return await set_link(
        conn, ctx, "company_tags", "company_id", company_id, tag_id, present=present
    )


async def company_tags(
    conn: Connection, ctx: OrgContext, company_ids: Sequence[UUID]
) -> dict[UUID, list[dict[str, Any]]]:
    cur = await conn.execute(
        "select l.company_id, t.id, t.name, t.color from company_tags l"
        " join tags t on t.id = l.tag_id and t.organization_id = l.organization_id"
        " where l.organization_id = %s and l.company_id = any(%s)"
        " and l.deleted_at is null and t.deleted_at is null order by t.name",
        (ctx.org.id, list(company_ids)),
    )
    tags: dict[UUID, list[dict[str, Any]]] = {}
    for row in await cur.fetchall():
        tags.setdefault(row["company_id"], []).append(
            {"id": str(row["id"]), "name": row["name"], "color": row["color"]}
        )
    return tags


async def owners(
    conn: Connection, ctx: OrgContext, user_ids: set[UUID]
) -> dict[UUID, dict[str, Any]]:
    """Owner display info: name, and whether they can still work with records."""
    if not user_ids:
        return {}
    cur = await conn.execute(
        "select u.id, u.display_name, m.status, m.role from users u"
        " left join memberships m on m.user_id = u.id and m.organization_id = %s"
        " where u.id = any(%s)",
        (ctx.org.id, list(user_ids)),
    )
    return {
        row["id"]: {
            "id": str(row["id"]),
            "name": row["display_name"],
            "active": row["status"] == "active",
            # A Läsare (or a former member) can no longer edit the record.
            "read_only": row["role"] is not None
            and "records.write" not in permissions_for(row["role"]),
        }
        for row in await cur.fetchall()
    }


def company_out(
    row: Mapping[str, Any],
    tags: list[dict[str, Any]],
    owner: dict[str, Any] | None,
) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "name": row["name"],
        "org_number": row["org_number"],
        "org_number_formatted": format_org_number(row["org_number"]) if row["org_number"] else None,
        "domain": row["domain"],
        "website_url": row["website_url"],
        "industry": row["industry"],
        "status": row["status"],
        "lead_source": row["lead_source"],
        "lead_source_detail": row["lead_source_detail"],
        "phone": row["phone"],
        "phone_display": phone_display(row["phone"]),
        "address_line1": row["address_line1"],
        "address_line2": row["address_line2"],
        "postal_code": row["postal_code"],
        "city": row["city"],
        "country": row["country"],
        "linkedin_url": row["linkedin_url"],
        "description": row["description"],
        "owner_user_id": str(row["owner_user_id"]) if row["owner_user_id"] else None,
        "owner": owner,
        "tags": tags,
        "created_at": row["created_at"].isoformat(),
        "updated_at": row["updated_at"].isoformat(),
    }


async def present(
    conn: Connection, ctx: OrgContext, rows: Sequence[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    """API shape for rows, with their tags and owners in two queries."""
    tags = await company_tags(conn, ctx, [row["id"] for row in rows])
    people = await owners(conn, ctx, {row["owner_user_id"] for row in rows if row["owner_user_id"]})
    names = await user_names(conn, rows)
    out = [
        {
            **company_out(row, tags.get(row["id"], []), people.get(row["owner_user_id"])),
            **audit_fields(row, names),
        }
        for row in rows
    ]
    return await custom_fields.decorate(conn, ctx, ENTITY, rows, out)


async def list_companies(
    conn: Connection, ctx: OrgContext, *, q: str | None, limit: int, offset: int
) -> tuple[list[dict[str, Any]], int]:
    """Live companies in name order; `q` matches name, org.nr or domain (accent-blind)."""
    search = (q or "").strip()
    params: dict[str, Any] = {"org": ctx.org.id, "limit": limit, "offset": offset}
    where = "organization_id = %(org)s and deleted_at is null"
    if search:
        where += (
            " and (f_unaccent(lower(name)) like '%%' || f_unaccent(lower(%(q)s)) || '%%'"
            " or org_number = %(digits)s or lower(domain) like lower(%(q)s) || '%%')"
        )
        params["q"] = search
        params["digits"] = normalize_org_number(search) or ""
    cur = await conn.execute(
        f"select count(*) as n from companies where {where}",  # noqa: S608 - fixed fragments
        params,
    )
    total_row = await cur.fetchone()
    cur = await conn.execute(
        f"select * from companies where {where}"  # noqa: S608 - fixed fragments
        ' order by name collate "sv-SE-x-icu", id limit %(limit)s offset %(offset)s',
        params,
    )
    rows = await cur.fetchall()
    return await present(conn, ctx, rows), int(total_row["n"]) if total_row else 0
