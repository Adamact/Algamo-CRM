"""Retention review, "Gallring" (#117). Org admins only (`gdpr.erase`).

    GET  /api/o/{org_slug}/privacy/retention         flagged contacts, oldest activity first
    GET  /api/o/{org_slug}/privacy/retention/count   {count}: the badge on Integritet
    POST /api/o/{org_slug}/privacy/retention/keep    {contact_ids, keep_until, reason}
    POST /api/o/{org_slug}/privacy/retention/erase   {contact_ids, confirmation}

Keep and erase take at most 100 contacts, all of them flagged contacts of this
organization (404 otherwise). The bulk erasure is one request, counted once against the
`gdpr_erasure` bucket, in one transaction, and writes one erasure log entry per contact.
"""

from datetime import date
from typing import Annotated, Any
from uuid import UUID

from fastapi import Depends
from pydantic import BaseModel, Field

from crm.auth.deps import get_settings_dep
from crm.core.config import Settings
from crm.core.errors import ApiError
from crm.gdpr import erasure
from crm.gdpr.email_hash import SuppressionKeyMissing
from crm.gdpr.journal import JournalError
from crm.privacy import retention as service
from crm.security.ratelimit import rate_limit
from crm.tenant.context import OrgContextDep
from crm.tenant.endpoints import NO_RECORD_INPUT, org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import org_tx

router = org_router(tags=["privacy"])

OWN = "lists the caller's own organization's flagged contacts; no record ids as input"


@org_endpoint(
    router,
    "GET",
    "/privacy/retention",
    permission="gdpr.erase",
    kind="list",
    isolation=NO_RECORD_INPUT,
    reason=OWN,
)
async def flagged(ctx: OrgContextDep) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        return {
            "contacts": await service.flagged_contacts(conn, ctx.org.id),
            "count": await service.flagged_count(conn, ctx.org.id),
            "bulk_limit": service.BULK_LIMIT,
        }


@org_endpoint(
    router,
    "GET",
    "/privacy/retention/count",
    permission="gdpr.erase",
    kind="read",
    isolation=NO_RECORD_INPUT,
    reason=OWN,
)
async def count(ctx: OrgContextDep) -> dict[str, int]:
    async with org_tx(ctx) as conn:
        return {"count": await service.flagged_count(conn, ctx.org.id)}


class KeepBody(BaseModel):
    contact_ids: list[UUID] = Field(min_length=1, max_length=service.BULK_LIMIT)
    keep_until: date
    reason: str = Field(min_length=1, max_length=500)


def other_org_keep(f: Any) -> dict[str, Any]:
    """Isolation fixture (#20): A's admin names organization B's contact."""
    return {
        "path": {},
        "json": {
            "contact_ids": [str(f.b.person.id)],
            "keep_until": "2099-01-01",
            "reason": "Aktuell nästa säsong",
        },
    }


def other_org_erase(f: Any) -> dict[str, Any]:
    return {
        "path": {},
        "json": {"contact_ids": [str(f.b.person.id)], "confirmation": erasure.CONFIRMATION},
    }


@org_endpoint(
    router,
    "POST",
    "/privacy/retention/keep",
    permission="gdpr.erase",
    kind="write",
    isolation=other_org_keep,
)
async def keep(ctx: OrgContextDep, body: KeepBody) -> dict[str, int]:
    async with org_tx(ctx) as conn:
        kept = await service.keep_contacts(
            conn, ctx, body.contact_ids, body.keep_until, body.reason
        )
        return {"kept": kept, "count": await service.flagged_count(conn, ctx.org.id)}


class EraseBody(BaseModel):
    contact_ids: list[UUID] = Field(min_length=1, max_length=service.BULK_LIMIT)
    # One typed RADERA for the whole selection.
    confirmation: str = Field(max_length=20)


@org_endpoint(
    router,
    "POST",
    "/privacy/retention/erase",
    permission="gdpr.erase",
    kind="write",
    isolation=other_org_erase,
    dependencies=[Depends(rate_limit("gdpr_erasure"))],
)
async def erase(
    ctx: OrgContextDep,
    body: EraseBody,
    settings: Annotated[Settings, Depends(get_settings_dep)],
) -> dict[str, Any]:
    if body.confirmation.strip() != erasure.CONFIRMATION:
        raise ApiError(422, "confirmation_required")
    try:
        async with org_tx(ctx) as conn:
            result = await service.erase_contacts(
                conn, ctx, settings, body.contact_ids, settings.gdpr_journal_dir
            )
            result["count"] = await service.flagged_count(conn, ctx.org.id)
    except JournalError:
        # Nothing was deleted: the transaction rolled back.
        raise ApiError(503, "erasure_journal_unavailable") from None
    except SuppressionKeyMissing:
        # GDPR_SUPPRESSION_KEY is not set on this server yet; nothing was touched.
        raise ApiError(503, "erasure_not_configured") from None
    return result
