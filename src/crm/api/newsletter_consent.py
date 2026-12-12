"""Newsletter consent and the marketing suppression list (#138). Org-scoped; every
mutation is in the audit log (the request row of #19 and a `newsletter.*` entry). Nothing
is sent (R1). The UI is #139.

    GET    /api/o/{org_slug}/people/{person_id}/newsletter           records.read
           the contact's consent status, proof and suppression state, and the chip's
           `summary` {state, status, since} (#139); IP address and user agent only for
           admins (org.settings.update)
    POST   /api/o/{org_slug}/people/{person_id}/newsletter/opt-out   records.write {note}
    POST   /api/o/{org_slug}/people/{person_id}/newsletter/existing-customer
           records.write {customer_since, opt_out_offered_at_collection: true}
    DELETE /api/o/{org_slug}/people/{person_id}/newsletter/existing-customer  records.write
           withdraws that basis (`crm_manual`); no suppression: nobody opted out
    GET    /api/o/{org_slug}/newsletter/suppressions?reason=&limit=&offset=   admins
           hash prefix, reason, source and dates; never an address
    POST   /api/o/{org_slug}/newsletter/suppressions/check {email}    admins, rate limited
    POST   /api/o/{org_slug}/newsletter/suppressions {email, note}    admins: admin_block
           (an address with a live suppression: 200, that row, already_suppressed, #301)
    GET    /api/o/{org_slug}/settings/newsletter/general              admins
    PUT    /api/o/{org_slug}/settings/newsletter/general {store_consent_ip}   admins

Errors: `not_found`, `invalid_field`, `no_email`, `opt_out_not_offered`,
`company_not_customer` (UI: "Företaget är inte markerat som kund."),
`newsletter_suppressed`, `newsletter_consent_active`, `rate_limited`, and 503
`newsletter_not_configured` while GDPR_SUPPRESSION_KEY is missing on a server.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date, datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import Depends, Query, Response
from psycopg import sql
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from crm.audit.service import log_audit
from crm.auth.deps import get_settings_dep
from crm.auth.permissions import can
from crm.core.config import Settings
from crm.core.errors import ApiError
from crm.gdpr.email_hash import SuppressionKeyMissing
from crm.kunder.people import live_person
from crm.newsletter import consent as service
from crm.newsletter.eligibility import (
    batch_draft_skip_reason,
    hashes_of,
    is_suppressed,
    newsletter_audience_sql,
)
from crm.newsletter.settings import (
    NewsletterSettings,
    newsletter_settings,
    save_newsletter_settings,
)
from crm.newsletter.status import summaries
from crm.newsletter.terms import ACTIVE, CHANNEL
from crm.security.ratelimit import rate_limit
from crm.tenant.context import OrgContext, OrgContextDep
from crm.tenant.endpoints import NO_RECORD_INPUT, org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import Connection, org_tx

router = org_router(tags=["newsletter"])

SettingsDep = Annotated[Settings, Depends(get_settings_dep)]
Reason = Literal[
    "unsubscribed", "hard_bounce", "complaint", "manual_opt_out", "erased", "admin_block"
]
HASH_PREFIX = 12
OWN_ORG = "acts on the caller's own organization's suppression list; no record ids as input"


class OptOutBody(BaseModel):
    model_config = ConfigDict(extra="ignore")

    note: str | None = Field(default=None, max_length=2000)


class ExistingCustomerBody(BaseModel):
    model_config = ConfigDict(extra="ignore")

    customer_since: date
    opt_out_offered_at_collection: bool


class EmailBody(BaseModel):
    model_config = ConfigDict(extra="ignore")

    email: str = Field(max_length=320)


class BlockBody(EmailBody):
    note: str | None = Field(default=None, max_length=2000)


class SettingsBody(BaseModel):
    # Unknown keys are ignored: the organization is the URL's.
    model_config = ConfigDict(extra="ignore")

    store_consent_ip: bool | None = None


def other_org_person(f: Any) -> dict[str, Any]:
    """Isolation fixture (#20): A's caller names organization B's contact, who has a
    newsletter consent and a suppression."""
    return {"path": {"person_id": f.b.newsletter.person_id}, "json": {"note": "Ring inte"}}


def other_org_existing_customer(f: Any) -> dict[str, Any]:
    return {
        "path": {"person_id": f.b.newsletter.person_id},
        "json": {"customer_since": "2025-01-01", "opt_out_offered_at_collection": True},
    }


@contextmanager
def _configured() -> Iterator[None]:
    """Without GDPR_SUPPRESSION_KEY on a server no address can be hashed: 503."""
    try:
        yield
    except SuppressionKeyMissing:
        raise ApiError(503, "newsletter_not_configured") from None


def _iso(value: date | datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def present_consent(ctx: OrgContext, row: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": str(row["id"]),
        "channel": row["channel"],
        "basis": row["basis"],
        "status": row["status"],
        "source": row["source"],
        "source_detail": row["source_detail"],
        "email": row["email"],
        "consent_text": row["consent_text"],
        "consent_text_version": row["consent_text_version"],
        "requested_at": _iso(row["requested_at"]),
        "confirmed_at": _iso(row["confirmed_at"]),
        "withdrawn_at": _iso(row["withdrawn_at"]),
        "withdrawal_source": row["withdrawal_source"],
        "expired_at": _iso(row["expired_at"]),
        "customer_since": _iso(row["customer_since"]),
        "opt_out_offered_at_collection": row["opt_out_offered_at_collection"],
        "attested_by_user_id": str(row["attested_by_user_id"])
        if row["attested_by_user_id"]
        else None,
    }
    # Proof of consent, but personal data the members do not need: admins only.
    if can(ctx, "org.settings.update"):
        out["ip_address"] = str(row["ip_address"]) if row["ip_address"] is not None else None
        out["user_agent"] = row["user_agent"]
    return out


def present_suppression(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "hash_prefix": row["email_hash"][:HASH_PREFIX],
        "reason": row["reason"],
        "source": row["source"],
        "note": row["note"],
        "created_at": _iso(row["created_at"]),
        "created_by_user_id": str(row["created_by_user_id"]) if row["created_by_user_id"] else None,
        "lifted_at": _iso(row["lifted_at"]),
        "lifted_by_consent_id": str(row["lifted_by_consent_id"])
        if row["lifted_by_consent_id"]
        else None,
    }


async def person_newsletter(
    conn: Connection, ctx: OrgContext, settings: Settings, person_id: UUID
) -> dict[str, Any]:
    """The contact's newsletter state: every consent (newest first), the live one, the
    suppressions of their addresses, whether they are in the audience and why a batch
    draft would skip them."""
    await live_person(conn, ctx, person_id)
    cur = await conn.execute(
        "select * from marketing_consents where organization_id = %s and person_id = %s"
        " and channel = %s order by requested_at desc, id desc",
        (ctx.org.id, person_id, CHANNEL),
    )
    consents = [dict(row) for row in await cur.fetchall()]
    cur = await conn.execute(
        "select email from person_emails where organization_id = %s and person_id = %s"
        " and deleted_at is null",
        (ctx.org.id, person_id),
    )
    hashes = hashes_of(settings, ctx.org.id, [row["email"] for row in await cur.fetchall()])
    cur = await conn.execute(
        "select * from marketing_suppressions where organization_id = %s"
        " and email_hash = any(%s) order by created_at desc, id desc",
        (ctx.org.id, hashes),
    )
    suppressions = [dict(row) for row in await cur.fetchall()]
    cur = await conn.execute(
        sql.SQL("select 1 from ({}) a where a.person_id = %s").format(
            newsletter_audience_sql(ctx.org.id)
        ),
        (person_id,),
    )
    in_audience = await cur.fetchone() is not None
    active = next((c for c in consents if c["status"] in ACTIVE), None)
    suppressed = any(s["lifted_at"] is None for s in suppressions)
    if suppressed:
        status = "suppressed"
    elif active is not None:
        status = "subscribed" if active["status"] == "confirmed" else "pending"
    else:
        status = "not_subscribed"
    summary = (await summaries(conn, settings, ctx.org.id, [person_id]))[person_id]
    return {
        "status": status,
        # The chip (#139), as the people list shows it: state and since.
        "summary": summary.as_json(),
        "in_audience": in_audience,
        "suppressed": suppressed,
        "batch_draft_skip_reason": await batch_draft_skip_reason(
            conn, settings, ctx.org.id, person_id
        ),
        "consent": present_consent(ctx, active) if active else None,
        "consents": [present_consent(ctx, c) for c in consents],
        "suppressions": [present_suppression(s) for s in suppressions],
    }


@org_endpoint(
    router,
    "GET",
    "/people/{person_id}/newsletter",
    permission="records.read",
    kind="read",
    isolation=other_org_person,
)
async def get_person_newsletter(
    ctx: OrgContextDep, person_id: UUID, settings: SettingsDep
) -> dict[str, Any]:
    with _configured():
        async with org_tx(ctx) as conn:
            return await person_newsletter(conn, ctx, settings, person_id)


@org_endpoint(
    router,
    "POST",
    "/people/{person_id}/newsletter/opt-out",
    permission="records.write",
    kind="write",
    isolation=other_org_person,
)
async def opt_out(
    ctx: OrgContextDep, person_id: UUID, body: OptOutBody, settings: SettingsDep
) -> dict[str, Any]:
    with _configured():
        async with org_tx(ctx) as conn:
            results = await service.opt_out_person(
                conn, settings, ctx.org.id, person_id, actor_user_id=ctx.user.id, note=body.note
            )
            await log_audit(
                conn,
                ctx,
                "newsletter.opted_out",
                target=("person", person_id),
                metadata={"person_id": str(person_id), "count": len(results)},
            )
            return await person_newsletter(conn, ctx, settings, person_id)


@org_endpoint(
    router,
    "POST",
    "/people/{person_id}/newsletter/existing-customer",
    permission="records.write",
    kind="write",
    isolation=other_org_existing_customer,
)
async def set_existing_customer(
    ctx: OrgContextDep, person_id: UUID, body: ExistingCustomerBody, settings: SettingsDep
) -> dict[str, Any]:
    with _configured():
        async with org_tx(ctx) as conn:
            row = await service.set_existing_customer(
                conn,
                settings,
                ctx.org.id,
                person_id,
                customer_since=body.customer_since,
                opt_out_offered=body.opt_out_offered_at_collection,
                actor_user_id=ctx.user.id,
            )
            await log_audit(
                conn,
                ctx,
                "newsletter.existing_customer_set",
                target=("person", person_id),
                metadata={"person_id": str(person_id), "consent_id": str(row["id"])},
            )
            return await person_newsletter(conn, ctx, settings, person_id)


@org_endpoint(
    router,
    "DELETE",
    "/people/{person_id}/newsletter/existing-customer",
    permission="records.write",
    kind="write",
    isolation=other_org_person,
)
async def end_existing_customer(
    ctx: OrgContextDep, person_id: UUID, settings: SettingsDep
) -> dict[str, Any]:
    with _configured():
        async with org_tx(ctx) as conn:
            rows = await service.end_existing_customer(
                conn, ctx.org.id, person_id, actor_user_id=ctx.user.id
            )
            await log_audit(
                conn,
                ctx,
                "newsletter.existing_customer_withdrawn",
                target=("person", person_id),
                metadata={"person_id": str(person_id), "count": len(rows)},
            )
            return await person_newsletter(conn, ctx, settings, person_id)


# --- the suppression list -------------------------------------------------------------------


@org_endpoint(
    router,
    "GET",
    "/newsletter/suppressions",
    permission="org.settings.update",
    kind="list",
    isolation=NO_RECORD_INPUT,
    reason=OWN_ORG,
)
async def list_suppressions(
    ctx: OrgContextDep,
    reason: Annotated[Reason | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        cur = await conn.execute(
            "select count(*) as n from marketing_suppressions where organization_id = %s"
            " and (%s::text is null or reason = %s)",
            (ctx.org.id, reason, reason),
        )
        row = await cur.fetchone()
        total = int(row["n"]) if row else 0
        cur = await conn.execute(
            "select * from marketing_suppressions where organization_id = %s"
            " and (%s::text is null or reason = %s)"
            " order by created_at desc, id desc limit %s offset %s",
            (ctx.org.id, reason, reason, limit, offset),
        )
        items = [present_suppression(dict(r)) for r in await cur.fetchall()]
    return {"items": items, "total": total, "limit": limit, "offset": offset}


@org_endpoint(
    router,
    "POST",
    "/newsletter/suppressions/check",
    permission="org.settings.update",
    kind="write",
    isolation=NO_RECORD_INPUT,
    reason="looks up one address in the caller's own organization; no record ids as input",
    dependencies=[Depends(rate_limit("newsletter_suppression_check"))],
)
async def check_suppression(
    ctx: OrgContextDep, body: EmailBody, settings: SettingsDep
) -> dict[str, Any]:
    address = service.clean_address(body.email)
    with _configured():
        async with org_tx(ctx) as conn:
            found = await is_suppressed(conn, settings, ctx.org.id, address)
            await log_audit(conn, ctx, "newsletter.suppression_checked", metadata={})
    return {
        "suppressed": found is not None,
        "reason": found.reason if found else None,
        "created_at": _iso(found.created_at) if found else None,
    }


@org_endpoint(
    router,
    "POST",
    "/newsletter/suppressions",
    permission="org.settings.update",
    kind="write",
    isolation=NO_RECORD_INPUT,
    reason=OWN_ORG,
    status_code=201,
)
async def block_address(
    ctx: OrgContextDep, body: BlockBody, settings: SettingsDep, response: Response
) -> dict[str, Any]:
    with _configured():
        async with org_tx(ctx) as conn:
            # Already suppressed: one live row per address, not one per click (#301).
            hash_value = service.email_hash(settings, ctx.org.id, service.clean_address(body.email))
            cur = await conn.execute(
                "select * from marketing_suppressions where organization_id = %s"
                " and email_hash = %s and lifted_at is null order by created_at, id limit 1",
                (ctx.org.id, hash_value),
            )
            existing = await cur.fetchone()
            if existing is not None:
                response.status_code = 200
                return {"suppression": present_suppression(existing), "already_suppressed": True}
            result = await service.suppress(
                conn,
                settings,
                ctx.org.id,
                body.email,
                reason="admin_block",
                source="crm_admin",
                actor_user_id=ctx.user.id,
                note=body.note,
            )
            suppression = result["suppression"]
            await log_audit(
                conn,
                ctx,
                "newsletter.suppression_added",
                metadata={"suppression_id": str(suppression["id"]), "reason": "admin_block"},
            )
    return {"suppression": present_suppression(suppression), "already_suppressed": False}


# --- settings ------------------------------------------------------------------------------


def _settings(value: NewsletterSettings) -> dict[str, Any]:
    return value.model_dump(mode="json")


@org_endpoint(
    router,
    "GET",
    "/settings/newsletter/general",
    permission="org.settings.update",
    kind="read",
    isolation=NO_RECORD_INPUT,
    reason="reads the caller's own organization's newsletter settings",
)
async def get_newsletter_settings(ctx: OrgContextDep) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        return {"settings": _settings(await newsletter_settings(conn, ctx))}


@org_endpoint(
    router,
    "PUT",
    "/settings/newsletter/general",
    permission="org.settings.update",
    kind="write",
    isolation=NO_RECORD_INPUT,
    reason="changes the caller's own organization's newsletter settings",
)
async def put_newsletter_settings(ctx: OrgContextDep, body: SettingsBody) -> dict[str, Any]:
    patch = {
        name: getattr(body, name)
        for name in body.model_fields_set
        if getattr(body, name) is not None
    }
    try:
        async with org_tx(ctx) as conn:
            saved = await save_newsletter_settings(conn, ctx, patch)
    except ValidationError as error:
        field = str(error.errors()[0]["loc"][0]) if error.errors() else "settings"
        raise ApiError(422, "invalid_field", details={"field": field}) from None
    return {"settings": _settings(saved)}
