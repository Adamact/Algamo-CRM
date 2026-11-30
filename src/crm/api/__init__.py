"""HTTP API: one router module per area, all mounted under /api.

Protected by default: every router is included in `protected` (which depends on
`require_user`) unless its routes are listed in PUBLIC_ROUTES. A new area router goes into
`build_api_router` under `protected`; an org-scoped area uses
`crm.tenant.routing.org_router()` (see docs/architecture/multi-tenancy.md).
tests/unit/test_route_protection.py fails on any route outside PUBLIC_ROUTES that does
not depend on `require_user`.
"""

from fastapi import APIRouter, Depends

from crm.api import (
    audit_log,
    auth,
    auth_microsoft,
    csp_report,
    health,
    invitations,
    me_organizations,
    members,
    meta,
    org_context,
    org_settings,
    records,
    test_login,
    timeline,
    trash,
)
from crm.auth.deps import require_user
from crm.core.config import Settings

# (method, path) pairs reachable without a session. Keep this list short.
PUBLIC_ROUTES: frozenset[tuple[str, str]] = frozenset(
    {
        ("GET", "/api/health"),
        # Browsers send CSP violation reports without a session (#103); logs only.
        ("POST", "/api/csp-report"),
        ("GET", "/api/auth/options"),
        ("POST", "/api/auth/login"),
        # Only mounted when test login is enabled (crm.api.auth.test_login_enabled).
        ("POST", "/api/test/login"),
        # Sign in with Microsoft (#7).
        ("GET", "/api/auth/microsoft/start"),
        ("GET", "/api/auth/microsoft/callback"),
    }
)


def build_api_router(settings: Settings) -> APIRouter:
    public = APIRouter()
    public.include_router(health.router)
    public.include_router(csp_report.router)
    public.include_router(auth.public_router)
    public.include_router(auth_microsoft.router)
    if auth.test_login_enabled(settings):
        public.include_router(test_login.router)

    protected = APIRouter(dependencies=[Depends(require_user)])
    protected.include_router(auth.router)
    protected.include_router(me_organizations.router)
    # Org-scoped areas (crm.tenant.routing.org_router): /api/o/{org_slug}/...
    protected.include_router(org_context.router)
    protected.include_router(timeline.router)
    protected.include_router(meta.router)
    protected.include_router(records.router)
    protected.include_router(trash.router)
    protected.include_router(audit_log.router)
    protected.include_router(org_settings.router)
    protected.include_router(members.router)
    protected.include_router(invitations.router)

    api = APIRouter()
    api.include_router(public)
    api.include_router(protected)
    return api
