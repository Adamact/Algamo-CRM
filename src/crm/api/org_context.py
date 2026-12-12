"""`GET /api/o/{org_slug}/context`: the organization, the caller's membership and what
the caller may do."""

from crm.tenant.context import OrgContextDep
from crm.tenant.endpoints import NO_RECORD_INPUT, org_endpoint
from crm.tenant.routing import org_router

router = org_router(tags=["tenancy"])


@org_endpoint(
    router,
    "GET",
    "/context",
    permission="records.read",
    kind="read",
    isolation=NO_RECORD_INPUT,
    reason="returns only the caller's own organization and membership",
)
async def org_context(ctx: OrgContextDep) -> dict[str, object]:
    org = ctx.org
    return {
        "organization": {
            "id": str(org.id),
            "name": org.name,
            "slug": org.slug,
            "kind": org.kind,
            "locale": org.default_locale,
            "time_zone": org.time_zone,
            "currency": org.currency,
            "accent_color": org.accent_color,
            # Offboarding (#118): read-only until this date (the banner).
            "offboarding_scheduled_at": org.offboarding_scheduled_at.isoformat()
            if org.offboarding_scheduled_at
            else None,
        },
        "membership": {"role": ctx.membership.role, "title": ctx.membership.title},
        "permissions": sorted(ctx.permissions),
        # A platform admin working through a support grant (#33): the red banner.
        "support": (
            {"level": ctx.support.level, "expires_at": ctx.support.expires_at.isoformat()}
            if ctx.support is not None
            else None
        ),
    }
