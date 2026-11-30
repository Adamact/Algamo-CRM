"""`GET /api/o/{org_slug}/context`: the organization and the caller's membership."""

from crm.tenant.context import OrgContextDep
from crm.tenant.routing import org_router

router = org_router(tags=["tenancy"])


@router.get("/context")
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
        },
        "membership": {"role": ctx.membership.role, "title": ctx.membership.title},
    }
