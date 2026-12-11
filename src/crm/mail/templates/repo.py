"""Email templates of the current organization (#72). Run inside `org_tx(ctx)`.

Saving checks every `{variable}` against the registry: an unknown one is a 422
`unknown_variable` with the key, the closest known key and where it is, which the UI shows
as "Okänd variabel: {kontakt.fornman}. Menade du {kontakt.fornamn}?". Making a template
the default clears the previous default for the same purpose, attempt and language. A
form save carries `expected_updated_at`; a stale one is a 409 `stale_write` naming the
member who saved last ("Mallen har ändrats av {namn}. …").

`attempt_number` (#92, "Används för uppföljning nr") is 1 to 10 and only for follow-up
templates; null means every attempt. Anything else is a 422 `invalid_template` on the
field `attempt_number`.
"""

from collections.abc import Mapping
from datetime import date, datetime
from typing import Any
from uuid import UUID

from crm.core.errors import ApiError
from crm.entities import soft_delete as trash
from crm.mail.templates.entity import ENTITY, LANGUAGES, PURPOSES, TABLE
from crm.mail.templates.render import UnknownVariable, find_unknown
from crm.mail.templates.variables import TemplateValues
from crm.tenant.context import OrgContext
from crm.tenant.scoped import StaleWriteError, fetch_one_scoped, insert_scoped, update_scoped
from crm.tenant.tx import Connection

FIELDS = ("name", "purpose", "attempt_number", "language", "subject", "body", "is_default")
LIMITS = {"name": 100, "subject": 200, "body": 5000}
COPY_SUFFIX = " (kopia)"
# "Används för uppföljning nr" (#92): 1 to 10, as the organization's maximum of attempts.
MAX_ATTEMPT = 10
ATTEMPT_PURPOSE = "follow_up"

# The preview's fictional sample (R2): no real person or company, and a sample last
# outreach for the follow-up variables (#92).
SAMPLE = TemplateValues(
    contact={"first_name": "Exempel", "last_name": "Exempelsson", "job_title": "VD"},
    company={"name": "Exempelbolaget AB"},
    deal={"name": "Exempelaffären"},
    extra={
        "last_outreach_date": date(2026, 11, 24),
        "last_outreach_subject": "Exempel på ämne",
    },
)


def invalid(field: str, reason: str = "invalid", **details: Any) -> ApiError:
    return ApiError(422, "invalid_template", details={"field": field, "reason": reason, **details})


def unknown_out(unknown: UnknownVariable) -> dict[str, Any]:
    return {
        "key": unknown.key,
        "suggestion": unknown.suggestion,
        "part": unknown.part,
        "position": unknown.position,
    }


def check_variables(subject: str, body: str) -> None:
    unknown = [*find_unknown(subject, "subject"), *find_unknown(body, "body")]
    if unknown:
        first = unknown[0]
        raise ApiError(
            422,
            "unknown_variable",
            details={
                "key": first.key,
                "suggestion": first.suggestion,
                "part": first.part,
                "position": first.position,
                "unknown": [
                    {
                        "key": u.key,
                        "suggestion": u.suggestion,
                        "part": u.part,
                        "position": u.position,
                    }
                    for u in unknown
                ],
            },
        )


def clean(values: Mapping[str, Any], current: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Validated columns from `values`; with `current`, a partial update."""
    out: dict[str, Any] = {}
    for name in FIELDS:
        if name not in values:
            continue
        value = values[name]
        if name in LIMITS:
            text = "" if value is None else str(value)
            if name == "name":
                text = " ".join(text.split())
                if not text:
                    raise invalid(name, "required")
            elif name == "subject":
                text = " ".join(text.split())
            else:
                text = text.replace("\r\n", "\n").replace("\r", "\n")
            if len(text) > LIMITS[name]:
                raise invalid(name, "too_long", max=LIMITS[name])
            out[name] = text
        elif name == "purpose":
            if value not in PURPOSES:
                raise invalid(name)
            out[name] = value
        elif name == "language":
            if value not in LANGUAGES:
                raise invalid(name)
            out[name] = value
        elif name == "attempt_number":
            if value is not None and (
                isinstance(value, bool)
                or not isinstance(value, int)
                or not 1 <= value <= MAX_ATTEMPT
            ):
                raise invalid(name)
            out[name] = value
        elif name == "is_default":
            if not isinstance(value, bool):
                raise invalid(name)
            out[name] = value
    if current is None:
        for required in ("name", "purpose", "subject", "body"):
            if required not in out:
                raise invalid(required, "required")
    merged = {**(current or {}), **out}
    if merged.get("attempt_number") is not None and merged.get("purpose") != ATTEMPT_PURPOSE:
        raise invalid("attempt_number", "follow_up_only")
    check_variables(merged.get("subject", ""), merged.get("body", ""))
    return out


async def _clear_default(
    conn: Connection, ctx: OrgContext, row: Mapping[str, Any], keep: UUID | None
) -> None:
    await conn.execute(
        "update email_templates set is_default = false, updated_by_user_id = %s"
        " where organization_id = %s and purpose = %s"
        " and coalesce(attempt_number, 0) = coalesce(%s::smallint, 0) and language = %s"
        " and is_default and deleted_at is null and id is distinct from %s",
        (ctx.user.id, ctx.org.id, row["purpose"], row["attempt_number"], row["language"], keep),
    )


async def live_template(conn: Connection, ctx: OrgContext, template_id: UUID) -> dict[str, Any]:
    row = await fetch_one_scoped(conn, ctx, TABLE, template_id)
    if row is None:
        raise ApiError(404, "not_found")
    return dict(row)


async def list_templates(
    conn: Connection,
    ctx: OrgContext,
    *,
    purpose: str | None = None,
    language: str | None = None,
    include_deleted: bool = False,
) -> list[dict[str, Any]]:
    cur = await conn.execute(
        "select * from email_templates where organization_id = %(org)s"
        " and (%(purpose)s::text is null or purpose = %(purpose)s)"
        " and (%(language)s::text is null or language = %(language)s)"
        " and (%(deleted)s or deleted_at is null)"
        " order by purpose, language, name, id",
        {"org": ctx.org.id, "purpose": purpose, "language": language, "deleted": include_deleted},
    )
    return [dict(r) for r in await cur.fetchall()]


async def create_template(
    conn: Connection, ctx: OrgContext, values: Mapping[str, Any]
) -> dict[str, Any]:
    cleaned = clean(values)
    cleaned.setdefault("language", "sv")
    cleaned.setdefault("attempt_number", None)
    if cleaned.get("is_default"):
        await _clear_default(conn, ctx, cleaned, None)
    return dict(await insert_scoped(conn, ctx, TABLE, cleaned))


async def _last_editor_name(conn: Connection, ctx: OrgContext, template_id: UUID) -> str | None:
    cur = await conn.execute(
        "select u.display_name from email_templates t"
        " left join users u on u.id = t.updated_by_user_id"
        " where t.organization_id = %s and t.id = %s",
        (ctx.org.id, template_id),
    )
    row = await cur.fetchone()
    return row["display_name"] if row else None


async def update_template(
    conn: Connection,
    ctx: OrgContext,
    template_id: UUID,
    values: Mapping[str, Any],
    expected_updated_at: datetime,
) -> dict[str, Any]:
    current = await live_template(conn, ctx, template_id)
    cleaned = clean(values, current)
    merged = {**current, **cleaned}
    if cleaned.get("is_default") or (
        merged["is_default"] and {"purpose", "attempt_number", "language"} & cleaned.keys()
    ):
        await _clear_default(conn, ctx, merged, template_id)
    try:
        row = await update_scoped(
            conn, ctx, TABLE, template_id, cleaned, expected_updated_at=expected_updated_at
        )
    except StaleWriteError:
        raise ApiError(
            409,
            "stale_write",
            details={"updated_by_name": await _last_editor_name(conn, ctx, template_id)},
        ) from None
    if row is None:
        raise ApiError(404, "not_found")
    return dict(row)


async def delete_template(conn: Connection, ctx: OrgContext, template_id: UUID) -> None:
    if not await trash.soft_delete(conn, ctx, ENTITY, [template_id]):
        raise ApiError(404, "not_found")


async def restore_template(conn: Connection, ctx: OrgContext, template_id: UUID) -> dict[str, Any]:
    result = await trash.restore(conn, ctx, ENTITY, [template_id])
    if template_id not in result.restored:
        failure = result.failed.get(template_id)
        if failure is None:
            raise ApiError(404, "not_found")
        code = str(failure.get("code"))
        raise ApiError(403 if code == "forbidden" else 409, code, details=failure)
    return await live_template(conn, ctx, template_id)


async def duplicate_template(
    conn: Connection, ctx: OrgContext, template_id: UUID
) -> dict[str, Any]:
    source = await live_template(conn, ctx, template_id)
    name = source["name"][: LIMITS["name"] - len(COPY_SUFFIX)] + COPY_SUFFIX
    values = {name_: source[name_] for name_ in FIELDS} | {"name": name, "is_default": False}
    return dict(await insert_scoped(conn, ctx, TABLE, values))


async def last_outreach(
    conn: Connection, ctx: OrgContext, contact_id: UUID, event_id: UUID | None = None
) -> dict[str, Any]:
    """`last_outreach_date` (the organization's local date) and `last_outreach_subject` of
    the contact's latest sent outreach, or of `event_id` (a follow-up's trigger). The
    subject only of an outreach logged by hand or sent by the caller: a mailbox's
    subjects follow MAIL's visibility rules (#80). Empty when there is none."""
    cur = await conn.execute(
        "select (e.occurred_at at time zone %(tz)s)::date as day, e.subject,"
        " (e.source = 'manual' or e.user_id = %(user)s) as subject_visible"
        " from outreach_events e where e.organization_id = %(org)s"
        " and e.contact_id = %(contact)s and e.type = 'sent' and e.voided_at is null"
        " and (%(event)s::uuid is null or e.id = %(event)s::uuid)"
        " order by e.occurred_at desc, e.id desc limit 1",
        {
            "tz": ctx.org.time_zone,
            "user": ctx.user.id,
            "org": ctx.org.id,
            "contact": contact_id,
            "event": event_id,
        },
    )
    row = await cur.fetchone()
    if row is None:
        return {}
    found: dict[str, Any] = {"last_outreach_date": row["day"]}
    if row["subject_visible"] and row["subject"]:
        found["last_outreach_subject"] = row["subject"]
    return found


async def organization_values(conn: Connection, ctx: OrgContext) -> dict[str, Any]:
    """`{organisation.namn}` and `{integritetslänk}` (#112): always the caller's own
    organization, read under its row-level security."""
    from crm.privacy.retention import org_privacy_settings

    privacy = await org_privacy_settings(conn, ctx.org.id)
    return {"name": ctx.org.name, "privacy_notice_url": privacy.privacy_notice_url}


async def preview_values(
    conn: Connection,
    ctx: OrgContext,
    sender: Mapping[str, Any],
    contact_id: UUID | None,
    deal_id: UUID | None,
    *,
    language: str | None = None,
    attempt: int | None = None,
) -> TemplateValues:
    """The values a preview renders with: the organization's own contact (and its company,
    its latest outreach) and deal, or the fictional sample. Another organization's record
    is not found. `language` and `attempt` are the template's (#92)."""
    base = {"sender": dict(sender), "organization": await organization_values(conn, ctx)}
    follow_up: dict[str, Any] = {
        "language": language or ctx.org.default_locale,
        "attempt": attempt or 1,
    }
    if contact_id is None and deal_id is None:
        return TemplateValues(
            contact=SAMPLE.contact,
            company=SAMPLE.company,
            extra={**SAMPLE.extra, **follow_up},
            **base,
        )
    contact = company = deal = None
    if contact_id is not None:
        cur = await conn.execute(
            "select p.first_name, p.last_name, p.job_title, c.name as company_name"
            " from people p left join companies c"
            " on c.id = p.company_id and c.organization_id = p.organization_id"
            " and c.deleted_at is null"
            " where p.organization_id = %s and p.id = %s and p.deleted_at is null",
            (ctx.org.id, contact_id),
        )
        row = await cur.fetchone()
        if row is None:
            raise ApiError(404, "not_found")
        contact = dict(row)
        company = {"name": row["company_name"]} if row["company_name"] else None
    if deal_id is not None:
        cur = await conn.execute(
            "select name from deals where organization_id = %s and id = %s and deleted_at is null",
            (ctx.org.id, deal_id),
        )
        deal_row = await cur.fetchone()
        if deal_row is None:
            raise ApiError(404, "not_found")
        deal = dict(deal_row)
    if contact_id is not None:
        follow_up |= await last_outreach(conn, ctx, contact_id)
    return TemplateValues(contact=contact, company=company, deal=deal, extra=follow_up, **base)
