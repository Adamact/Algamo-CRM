"""Admin consent for locked-down Microsoft 365 tenants (#71).

GET  /api/o/{org_slug}/mail/admin-consent        what the page and the banner show
POST /api/o/{org_slug}/mail/admin-consent/link   the link for IT (records the request)
POST /api/public/mail/admin-consent-link         the same link, signed out; stores nothing
GET  /api/mail/microsoft/admin-consent/callback  Microsoft's redirect after the admin's
                                                 answer; no session (the administrator is
                                                 usually not a CRM user)

The two public routes are listed in PUBLIC_ROUTES and rate limited per IP. The callback
always ends on `/admin-consent/result?status=granted|denied|invalid`, with the domain
when the state carries one: never an address, a tenant id or Microsoft's description.
"""

import logging
from typing import Annotated, Any
from urllib.parse import urlencode

from fastapi import APIRouter, Depends
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field

from crm.auth.deps import get_settings_dep
from crm.auth.oauth_state import StateInvalid
from crm.core.config import Settings
from crm.core.db import Database, get_db
from crm.core.errors import ApiError
from crm.mail import admin_consent as service
from crm.mail.repo import accounts
from crm.security.ratelimit import rate_limit
from crm.tenant.context import OrgContextDep, no_support_session
from crm.tenant.endpoints import NO_RECORD_INPUT, org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import org_tx, system_tx

logger = logging.getLogger("crm.mail")

# A support session (#33) never touches a mailbox.
router = org_router(tags=["mail"], dependencies=[Depends(no_support_session)])
LIMITED = [Depends(rate_limit("public_default"))]
public_router = APIRouter(tags=["mail"], dependencies=LIMITED)

OWN = "the caller's own organization and mailbox; a tenant domain is the only input"
RESULT_PATH = "/admin-consent/result"
SettingsDep = Annotated[Settings, Depends(get_settings_dep)]
DbDep = Annotated[Database, Depends(get_db)]


class LinkBody(BaseModel):
    # "Organisationens domän (t.ex. student.universitet.se)"; needed when the tenant of
    # the member's mailbox is unknown.
    domain: str | None = Field(default=None, max_length=300)


def _scopes() -> list[str]:
    """The delegated permissions the IT message lists, without the resource prefix."""
    return [scope.rsplit("/", 1)[-1] for scope in service.ADMIN_CONSENT_SCOPES]


def _consent(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "tenant_domain": row["tenant_domain"],
        "tenant_known": row["provider_tenant_id"] is not None,
        "status": row["status"],
        "granted_at": row["granted_at"].isoformat() if row["granted_at"] else None,
    }


async def _waiting_account(conn: Any, user_id: Any) -> dict[str, Any] | None:
    mine = [a for a in await accounts.list_accounts(conn, user_id) if a["provider"] == "microsoft"]
    return mine[0] if mine else None


def _account_tenant(account: dict[str, Any] | None) -> str | None:
    """The tenant of the member's mailbox when it is the one waiting for consent; personal
    accounts never enter the flow."""
    if account is None or account["status"] != "consent_required":
        return None
    tenant = account["provider_tenant_id"]
    if not tenant or tenant == service.CONSUMER_TENANT_ID:
        return None
    return str(tenant).lower()


@org_endpoint(
    router,
    "GET",
    "/mail/admin-consent",
    permission="records.read",
    kind="read",
    isolation=NO_RECORD_INPUT,
    reason=OWN,
)
async def overview(ctx: OrgContextDep, settings: SettingsDep) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        account = await _waiting_account(conn, ctx.user.id)
        consents = await service.list_consents(conn, ctx.org.id)
    waiting = account is not None and account["status"] == "consent_required"
    reason = account["status_reason"] if waiting and account else None
    return {
        "configured": bool(settings.microsoft_client_id),
        # Why Microsoft stopped the member's last attempt (from the account, when one
        # exists; the page also gets it as ?reason= right after the redirect).
        "reason": reason if reason in service.REASONS else None,
        "tenant_known": _account_tenant(account) is not None,
        "scopes": _scopes(),
        "privacy_policy_url": settings.privacy_policy_url,
        "consents": [_consent(row) for row in consents],
        "banner": service.shows_banner(consents, account, ctx.user.id),
    }


@org_endpoint(
    router,
    "POST",
    "/mail/admin-consent/link",
    permission="records.read",
    kind="write",
    isolation=NO_RECORD_INPUT,
    reason=OWN,
)
async def create_link(ctx: OrgContextDep, settings: SettingsDep, body: LinkBody) -> dict[str, Any]:
    if not settings.microsoft_client_id:
        raise ApiError(503, "not_configured")
    domain = service.normalize_domain(body.domain) if body.domain and body.domain.strip() else None
    async with org_tx(ctx) as conn:
        tenant_id = _account_tenant(await _waiting_account(conn, ctx.user.id))
        if tenant_id is None and domain is None:
            raise ApiError(422, "domain_required")
        row = await service.request_consent(
            conn,
            organization_id=ctx.org.id,
            user_id=ctx.user.id,
            tenant_id=tenant_id,
            domain=domain,
        )
    tenant = row["provider_tenant_id"] or row["tenant_domain"]
    state = service.sign_state(
        settings,
        service.ConsentState(
            organization_id=ctx.org.id,
            requested_by_user_id=ctx.user.id,
            consent_id=row["id"],
            tenant_id=row["provider_tenant_id"],
            domain=row["tenant_domain"],
        ),
    )
    return {
        "url": service.admin_consent_url(settings, tenant, state),
        "domain": row["tenant_domain"],
        "scopes": _scopes(),
        "consent": _consent(row),
    }


class PublicLinkBody(BaseModel):
    domain: str = Field(min_length=1, max_length=300)


@public_router.post("/public/mail/admin-consent-link")
async def public_link(body: PublicLinkBody, settings: SettingsDep) -> dict[str, Any]:
    """For people whose tenant blocks even sign-in. Touches no database."""
    domain = service.normalize_domain(body.domain)
    state = service.sign_state(settings, service.ConsentState(domain=domain))
    return {
        "url": service.admin_consent_url(settings, domain, state),
        "domain": domain,
        "scopes": _scopes(),
        "privacy_policy_url": settings.privacy_policy_url,
    }


def _result(status: str, domain: str | None = None) -> RedirectResponse:
    query = {"status": status}
    if domain:
        query["domain"] = domain
    return RedirectResponse(f"{RESULT_PATH}?{urlencode(query)}", status_code=302)


@public_router.get("/mail/microsoft/admin-consent/callback")
async def callback(
    db: DbDep,
    settings: SettingsDep,
    state: str = "",
    admin_consent: str = "",
    tenant: str = "",
    error: str = "",
) -> RedirectResponse:
    try:
        content = service.verify_state(settings, state)
    except StateInvalid as invalid:
        logger.info("admin consent state rejected", extra={"reason": invalid.reason})
        return _result("invalid")
    granted = admin_consent.lower() == "true" and not error
    tenant_id = tenant.strip().lower() if service.is_tenant_id(tenant) else None
    if granted and tenant_id is None:
        return _result("invalid")
    if granted and tenant_id == service.CONSUMER_TENANT_ID:
        return _result("invalid")
    if granted and content.tenant_id and content.tenant_id != tenant_id:
        # The link was made for another tenant than the one that answered.
        logger.info("admin consent tenant mismatch")
        return _result("invalid")
    if content.organization_id is not None:
        async with system_tx(db, content.organization_id) as conn:
            await service.record_outcome(conn, content, granted=granted, tenant_id=tenant_id)
    logger.info("admin consent answered", extra={"reason": "granted" if granted else "denied"})
    return _result("granted" if granted else "denied", content.domain)
