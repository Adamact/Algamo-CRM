"""Every API route needs a session unless it is listed in crm.api.PUBLIC_ROUTES.

A router added later without `require_user` in its dependency tree fails here.
"""

from collections.abc import Callable
from typing import Any

import pytest
from fastapi import APIRouter, Depends, FastAPI, routing
from fastapi.dependencies.models import Dependant

from crm.api import PUBLIC_ROUTES
from crm.auth.deps import require_user
from crm.main import create_app


def _depends_on(dependant: Dependant, target: Callable[..., Any]) -> bool:
    return any(d.call is target or _depends_on(d, target) for d in dependant.dependencies)


def _api_routes(app: FastAPI) -> list[Any]:
    """Every endpoint with its effective path and dependencies. FastAPI keeps included
    routers nested (app.routes holds the router, not its routes), so walk the flattened
    route contexts, which also carry the router-level dependencies."""
    return [c for c in routing.iter_route_contexts(app.routes) if hasattr(c, "dependant")]


def unprotected_routes(app: FastAPI) -> list[tuple[str, str]]:
    found = []
    for route in _api_routes(app):
        for method in sorted(route.methods or ()):
            if (method, route.path) in PUBLIC_ROUTES:
                continue
            if not _depends_on(route.dependant, require_user):
                found.append((method, route.path))
    return found


@pytest.fixture
def full_app(monkeypatch: pytest.MonkeyPatch) -> FastAPI:
    # Test login enabled, so its route is part of the walk too.
    monkeypatch.setenv("ENABLE_TEST_LOGIN", "true")
    return create_app()


def test_every_route_outside_the_public_list_requires_a_session(full_app: FastAPI) -> None:
    assert unprotected_routes(full_app) == []


def test_the_walk_covers_the_known_routes(full_app: FastAPI) -> None:
    paths = {route.path for route in _api_routes(full_app)}

    assert {
        "/api/health",
        "/api/csp-report",
        "/api/webhooks/graph/mail",
        "/api/webhooks/graph/lifecycle",
        "/api/inbound/forms/{endpoint_id}",
        "/api/webhooks/esp/{connection_id}",
        "/api/o/{org_slug}/settings/inbound-forms",
        "/api/o/{org_slug}/settings/inbound-forms/{endpoint_id}",
        "/api/o/{org_slug}/settings/inbound-forms/{endpoint_id}/rotate-secret",
        "/api/o/{org_slug}/settings/inbound-forms/{endpoint_id}/submissions",
        "/api/o/{org_slug}/settings/inbound-forms/{endpoint_id}/submissions/{submission_id}/retry",
        "/api/o/{org_slug}/quotes/{quote_id}/attachments",
        "/api/o/{org_slug}/attachments/{attachment_id}",
        "/api/o/{org_slug}/attachments/{attachment_id}/restore",
        "/api/o/{org_slug}/outreach-batches",
        "/api/o/{org_slug}/outreach-batches/recipients",
        "/api/o/{org_slug}/outreach-batches/{batch_id}",
        "/api/o/{org_slug}/outreach-batches/{batch_id}/items/{item_id}",
        "/api/o/{org_slug}/outreach-batches/{batch_id}/start",
        "/api/o/{org_slug}/outreach-batches/{batch_id}/cancel",
        "/api/o/{org_slug}/outreach-batches/{batch_id}/retry-failed",
        "/api/o/{org_slug}/settings/newsletter/esp",
        "/api/o/{org_slug}/settings/newsletter/esp/test",
        "/api/o/{org_slug}/settings/newsletter/esp/sync",
        "/api/o/{org_slug}/settings/newsletter/esp/webhook",
        "/api/o/{org_slug}/settings/newsletter/esp/webhook/rotate",
        "/api/o/{org_slug}/settings/newsletter/segments",
        "/api/o/{org_slug}/settings/newsletter/segments/{segment_id}",
        "/api/o/{org_slug}/settings/webhooks",
        "/api/o/{org_slug}/settings/webhooks/{endpoint_id}",
        "/api/o/{org_slug}/settings/webhooks/{endpoint_id}/test",
        "/api/o/{org_slug}/settings/webhooks/{endpoint_id}/deliveries",
        "/api/o/{org_slug}/settings/webhooks/deliveries/{delivery_id}/retry",
        "/api/o/{org_slug}/integrations/fortnox",
        "/api/o/{org_slug}/integrations/fortnox/connect",
        "/api/o/{org_slug}/integrations/fortnox/disconnect",
        "/api/admin/organizations/{org_id}/integrations/fortnox",
        "/api/auth/options",
        "/api/auth/login",
        "/api/auth/logout",
        "/api/auth/session",
        "/api/test/login",
        "/api/auth/microsoft/start",
        "/api/auth/microsoft/callback",
        "/api/me/organizations",
        "/api/me/sessions",
        "/api/me/notices",
        "/api/me/notices/{key}/dismiss",
        "/api/o/{org_slug}/settings/privacy/dpa",
        "/api/o/{org_slug}/settings/privacy/dpa/accept",
        "/api/me/preferences",
        "/api/mail/microsoft/callback",
        "/api/integrations/fortnox/callback",
        "/api/mail/microsoft/admin-consent/callback",
        "/api/public/mail/admin-consent-link",
        "/api/o/{org_slug}/mail/admin-consent",
        "/api/o/{org_slug}/mail/admin-consent/link",
        "/api/o/{org_slug}/mail/account",
        "/api/o/{org_slug}/mail/visibility",
        "/api/o/{org_slug}/records/{entity_type}/{entity_id}/emails",
        "/api/o/{org_slug}/emails/{message_id}",
        "/api/o/{org_slug}/mail/microsoft/connect",
        "/api/o/{org_slug}/mail/links",
        "/api/o/{org_slug}/mail/folders",
        "/api/o/{org_slug}/people/{person_id}/email-backfill",
        "/api/o/{org_slug}/mail/exclusions",
        "/api/o/{org_slug}/mail/exclusions/dry-run",
        "/api/o/{org_slug}/mail/exclusions/{exclusion_id}",
        "/api/o/{org_slug}/mail/links/{link_id}",
        "/api/o/{org_slug}/mail/account/sync",
        # An IMAP mailbox (#126): the caller's own, no record ids.
        "/api/o/{org_slug}/mail/imap",
        "/api/o/{org_slug}/mail/imap/link",
        "/api/o/{org_slug}/mail/imap/password",
        "/api/o/{org_slug}/mail/imap/disconnect",
        "/api/o/{org_slug}/mail/imap/sync",
        "/api/o/{org_slug}/email-templates",
        "/api/o/{org_slug}/email-templates/variables",
        "/api/o/{org_slug}/email-templates/preview",
        "/api/o/{org_slug}/email-templates/{template_id}",
        "/api/o/{org_slug}/email-templates/{template_id}/restore",
        "/api/o/{org_slug}/email-templates/{template_id}/duplicate",
        "/api/o/{org_slug}/email-templates/{template_id}/history",
        "/api/o/{org_slug}/mail/drafts",
        "/api/o/{org_slug}/mail/compose/{contact_id}",
        "/api/o/{org_slug}/mail/preferences",
        "/api/o/{org_slug}/mail/drafts/{draft_id}",
        "/api/o/{org_slug}/mail/drafts/{draft_id}/eml",
        "/api/o/{org_slug}/mail/drafts/{draft_id}/mark-sent",
        "/api/o/{org_slug}/outreach-events/{event_id}/void",
        "/api/o/{org_slug}/people/{contact_id}/outreach",
        "/api/o/{org_slug}/mail/links/{link_id}/unlink",
        "/api/o/{org_slug}/mail/account/disconnect",
        "/api/me/sessions/{session_id}",
        "/api/me/sessions/revoke-others",
        "/api/admin/organizations",
        "/api/admin/organizations/{organization_id}/invitations",
        "/api/admin/users",
        "/api/admin/users/{user_id}/reset-link",
        "/api/admin/users/{user_id}/deactivate",
        "/api/admin/users/{user_id}/reactivate",
        "/api/admin/organizations/slug-availability",
        "/api/o/{org_slug}/context",
        "/api/o/{org_slug}/meta/entities",
        "/api/o/{org_slug}/timeline/{entity_type}/{entity_id}",
        "/api/o/{org_slug}/records/{entity_type}/delete",
        "/api/o/{org_slug}/records/{entity_type}/restore",
        "/api/o/{org_slug}/trash",
        "/api/o/{org_slug}/handover/preview/{user_id}",
        "/api/o/{org_slug}/handover",
        "/api/o/{org_slug}/audit-log",
        "/api/o/{org_slug}/audit-log/export.csv",
        "/api/o/{org_slug}/export/view",
        "/api/o/{org_slug}/export/backup",
        "/api/o/{org_slug}/settings/general",
        "/api/o/{org_slug}/onboarding",
        "/api/o/{org_slug}/onboarding/dismiss",
        "/api/o/{org_slug}/onboarding/restore",
        "/api/o/{org_slug}/settings/slug",
        "/api/o/{org_slug}/settings/slug-availability",
        "/api/o/{org_slug}/settings/sections/{section}",
        "/api/o/{org_slug}/members",
        "/api/o/{org_slug}/members/{membership_id}",
        "/api/o/{org_slug}/members/{membership_id}/deactivate",
        "/api/o/{org_slug}/members/{membership_id}/reactivate",
        "/api/o/{org_slug}/members/{membership_id}/reset-link",
        "/api/o/{org_slug}/members/leave",
        "/api/o/{org_slug}/support-access",
        "/api/o/{org_slug}/support-access/{grant_id}/revoke",
        "/api/o/{org_slug}/members/expiry",
        "/api/o/{org_slug}/people/{person_id}/outreach-log",
        "/api/o/{org_slug}/deals/{deal_id}/outreach-log",
        "/api/o/{org_slug}/people/{person_id}/reply-log",
        "/api/o/{org_slug}/follow-ups/recompute/preview",
        "/api/o/{org_slug}/follow-ups/recompute",
        "/api/o/{org_slug}/follow-ups/recompute/status",
        "/api/o/{org_slug}/follow-ups",
        "/api/o/{org_slug}/follow-ups/{follow_up_id}",
        "/api/o/{org_slug}/follow-ups/{follow_up_id}/snooze",
        "/api/o/{org_slug}/follow-ups/{follow_up_id}/skip",
        "/api/o/{org_slug}/follow-ups/{follow_up_id}/complete",
        "/api/o/{org_slug}/follow-ups/{follow_up_id}/mark-replied",
        "/api/o/{org_slug}/follow-ups/{follow_up_id}/reassign",
        "/api/o/{org_slug}/follow-ups/{follow_up_id}/close-sequence",
        "/api/o/{org_slug}/follow-ups/{follow_up_id}/continue-sequence",
        "/api/o/{org_slug}/follow-ups/{follow_up_id}/cancel",
        "/api/o/{org_slug}/follow-ups/{follow_up_id}/draft",
        "/api/o/{org_slug}/follow-ups/undo/{token}",
        "/api/o/{org_slug}/follow-ups/queue",
        "/api/o/{org_slug}/follow-ups/queue/contacts/{contact_id}/recent",
        "/api/o/{org_slug}/follow-ups/bulk",
        "/api/o/{org_slug}/notifications",
        "/api/o/{org_slug}/notifications/summary",
        "/api/o/{org_slug}/notifications/preferences",
        "/api/o/{org_slug}/notifications/read-all",
        "/api/o/{org_slug}/notifications/{notification_id}/read",
        "/api/o/{org_slug}/invitations/bulk",
        "/api/o/{org_slug}/invitations",
        "/api/o/{org_slug}/invitations/{invitation_id}/rotate",
        "/api/o/{org_slug}/invitations/{invitation_id}/revoke",
        "/api/invitations/{token}",
        "/api/o/{org_slug}/records/{entity_type}/owner",
        "/api/o/{org_slug}/members/assignable",
        "/api/o/{org_slug}/field-options",
        "/api/o/{org_slug}/field-options/settings",
        "/api/o/{org_slug}/field-options/reorder",
        "/api/o/{org_slug}/field-options/{option_id}",
        "/api/o/{org_slug}/tags",
        "/api/o/{org_slug}/tags/{tag_id}",
        "/api/o/{org_slug}/tags/{tag_id}/merge",
        "/api/o/{org_slug}/meta/{entity_type}",
        "/api/o/{org_slug}/companies",
        "/api/o/{org_slug}/companies/{company_id}",
        "/api/o/{org_slug}/companies/{company_id}/restore",
        "/api/o/{org_slug}/companies/{company_id}/tags",
        "/api/o/{org_slug}/companies/{company_id}/tags/{tag_id}",
        "/api/o/{org_slug}/people",
        "/api/o/{org_slug}/people/{person_id}",
        "/api/o/{org_slug}/people/{person_id}/restore",
        "/api/o/{org_slug}/people/{person_id}/emails",
        "/api/o/{org_slug}/people/{person_id}/emails/{email_id}",
        "/api/o/{org_slug}/people/{person_id}/tags",
        "/api/o/{org_slug}/people/{person_id}/tags/{tag_id}",
        "/api/o/{org_slug}/pipelines",
        "/api/o/{org_slug}/gdpr/subjects",
        "/api/o/{org_slug}/gdpr/export",
        "/api/o/{org_slug}/gdpr/erasure-preview",
        "/api/o/{org_slug}/gdpr/erasures",
        "/api/o/{org_slug}/privacy/retention",
        "/api/o/{org_slug}/privacy/retention/count",
        "/api/o/{org_slug}/privacy/retention/keep",
        "/api/o/{org_slug}/privacy/retention/erase",
        "/api/o/{org_slug}/quick-add/parse",
        "/api/o/{org_slug}/quick-add/save",
        "/api/o/{org_slug}/settings/privacy",
        "/api/o/{org_slug}/people/{person_id}/privacy",
        "/api/o/{org_slug}/privacy/suppressions/remove",
        "/api/o/{org_slug}/records/{entity_type}/bulk",
        "/api/o/{org_slug}/duplicates/{entity_type}",
        "/api/o/{org_slug}/duplicate-pairs",
        "/api/o/{org_slug}/duplicate-pairs/counts",
        "/api/o/{org_slug}/duplicate-pairs/dismissals",
        "/api/o/{org_slug}/duplicate-pairs/dismissals/{dismissal_id}/revoke",
        "/api/o/{org_slug}/import-mappings",
        "/api/o/{org_slug}/import-mappings/suggest",
        "/api/o/{org_slug}/import-mappings/{template_id}",
        "/api/o/{org_slug}/import-mappings/{template_id}/restore",
        "/api/o/{org_slug}/import-mappings/{template_id}/history",
        "/api/o/{org_slug}/imports",
        "/api/o/{org_slug}/imports/targets",
        "/api/o/{org_slug}/imports/{batch_id}",
        "/api/o/{org_slug}/imports/{batch_id}/cancel",
        "/api/o/{org_slug}/imports/{batch_id}/sources",
        "/api/o/{org_slug}/imports/{batch_id}/sources/{source_id}",
        "/api/o/{org_slug}/imports/{batch_id}/sources/{source_id}/rows",
        "/api/o/{org_slug}/imports/{batch_id}/rows",
        "/api/o/{org_slug}/imports/{batch_id}/rows/bulk",
        "/api/o/{org_slug}/imports/{batch_id}/rows/{row_id}",
        "/api/o/{org_slug}/imports/{batch_id}/analyze",
        "/api/o/{org_slug}/imports/{batch_id}/commit",
        "/api/o/{org_slug}/imports/{batch_id}/undo-preview",
        "/api/o/{org_slug}/imports/{batch_id}/undo",
        "/api/o/{org_slug}/imports/{batch_id}/rows/{row_id}/action",
        "/api/o/{org_slug}/imports/{batch_id}/rows/{row_id}/diff",
        "/api/o/{org_slug}/pipelines/deal-counts",
        "/api/o/{org_slug}/pipelines/{pipeline_id}",
        "/api/o/{org_slug}/pipelines/{pipeline_id}/stages",
        "/api/o/{org_slug}/pipelines/{pipeline_id}/stages/reorder",
        "/api/o/{org_slug}/pipelines/{pipeline_id}/stages/{stage_id}",
        "/api/o/{org_slug}/deals",
        "/api/o/{org_slug}/deals/{deal_id}",
        "/api/o/{org_slug}/deals/{deal_id}/restore",
        "/api/o/{org_slug}/deals/{deal_id}/move",
        "/api/o/{org_slug}/records/{entity_type}",
        "/api/o/{org_slug}/notes",
        "/api/o/{org_slug}/deals/board",
        "/api/o/{org_slug}/deals/board/columns/{stage_id}",
        "/api/o/{org_slug}/dashboard/kpis",
        "/api/o/{org_slug}/dashboard/pipeline",
        "/api/o/{org_slug}/dashboard/overdue-by-member",
        "/api/o/{org_slug}/dashboard/funnel",
        "/api/o/{org_slug}/dashboard/funnel/units",
        "/api/o/{org_slug}/dashboard/reply-rate",
        "/api/o/{org_slug}/dashboard/lead-sources",
        "/api/o/{org_slug}/dashboard/goals",
        "/api/o/{org_slug}/tasks",
        "/api/o/{org_slug}/tasks/{task_id}",
        "/api/o/{org_slug}/tasks/{task_id}/restore",
        "/api/o/{org_slug}/tasks/{task_id}/complete",
        "/api/o/{org_slug}/tasks/{task_id}/reopen",
        "/api/o/{org_slug}/tasks/{task_id}/links",
        "/api/o/{org_slug}/tasks/{task_id}/links/{link_id}",
        "/api/o/{org_slug}/settings/calendar",
        "/api/o/{org_slug}/settings/calendar/ranges",
        "/api/o/{org_slug}/settings/calendar/ranges/{range_id}",
        "/api/o/{org_slug}/settings/calendar/ranges/{range_id}/restore",
        "/api/o/{org_slug}/settings/follow-ups",
        "/api/o/{org_slug}/settings/dashboard/funnel",
        "/api/o/{org_slug}/settings/goals",
        "/api/o/{org_slug}/settings/goals/{goal_id}",
        "/api/o/{org_slug}/settings/goals/{goal_id}/restore",
        "/api/o/{org_slug}/settings/follow-ups/preview",
        "/api/o/{org_slug}/settings/api-keys",
        "/api/o/{org_slug}/settings/api-keys/{key_id}",
        "/api/o/{org_slug}/settings/api-keys/{key_id}/revoke",
        "/api/o/{org_slug}/calendar/days",
        "/api/o/{org_slug}/calendar/holidays",
        "/api/o/{org_slug}/calendar/snooze-dates",
        "/api/o/{org_slug}/calendar/share",
        "/api/o/{org_slug}/calendar/disconnect",
        "/api/o/{org_slug}/records/{entity_type}/{entity_id}/meetings",
        "/api/o/{org_slug}/stage-suggestions",
        "/api/o/{org_slug}/stage-suggestions/{suggestion_id}/accept",
        "/api/o/{org_slug}/stage-suggestions/{suggestion_id}/dismiss",
        "/api/o/{org_slug}/search",
        "/api/o/{org_slug}/search/resolve",
        "/api/o/{org_slug}/sponsorship-packages",
        "/api/o/{org_slug}/sponsorship-packages/reorder",
        "/api/o/{org_slug}/sponsorship-packages/{package_id}",
        "/api/o/{org_slug}/quotes",
        "/api/o/{org_slug}/quotes/{quote_id}",
        "/api/o/{org_slug}/quotes/{quote_id}/restore",
        "/api/o/{org_slug}/quotes/{quote_id}/status",
        "/api/o/{org_slug}/quotes/{quote_id}/new-version",
        "/api/o/{org_slug}/quotes/{quote_id}/draft",
        "/api/o/{org_slug}/deals/{deal_id}/quotes",
        "/api/o/{org_slug}/companies/{company_id}/quotes",
        "/api/o/{org_slug}/quote-tiers",
        "/api/o/{org_slug}/quote-tiers/reorder",
        "/api/o/{org_slug}/quote-tiers/{tier_id}",
        "/api/o/{org_slug}/deals/{deal_id}/contributions",
        "/api/o/{org_slug}/deals/{deal_id}/contributions/{contribution_id}",
        "/api/o/{org_slug}/deals/{deal_id}/contributions/{contribution_id}/restore",
        "/api/o/{org_slug}/deals/{deal_id}/obligations",
        "/api/o/{org_slug}/deals/{deal_id}/obligations/from-package",
        "/api/o/{org_slug}/obligations/{obligation_id}",
        "/api/o/{org_slug}/obligations/{obligation_id}/restore",
        "/api/o/{org_slug}/custom-fields",
        "/api/o/{org_slug}/custom-fields/reorder",
        "/api/o/{org_slug}/custom-fields/{field_id}",
        "/api/o/{org_slug}/merge/preview/{entity_type}/{a}/{b}",
        "/api/o/{org_slug}/merge",
        "/api/o/{org_slug}/merge/{operation_id}/undo-preview",
        "/api/o/{org_slug}/merge/{operation_id}/undo",
        "/api/o/{org_slug}/merge/operations/{entity_type}/{record_id}",
        "/api/o/{org_slug}/views",
        "/api/o/{org_slug}/views/{view_id}",
        "/api/o/{org_slug}/views/{view_id}/duplicate",
        "/api/o/{org_slug}/views/{view_id}/history",
        "/api/o/{org_slug}/favorites",
        "/api/o/{org_slug}/favorites/{favorite_id}",
        "/api/o/{org_slug}/favorites/{favorite_id}/move",
        "/api/o/{org_slug}/notes/{note_id}",
        "/api/o/{org_slug}/notes/{note_id}/restore",
        "/api/o/{org_slug}/notes/{note_id}/links",
        "/api/o/{org_slug}/notes/{note_id}/links/{link_id}",
        "/api/invitations/{token}/register",
        "/api/invitations/{token}/microsoft",
        "/api/invitations/{token}/accept",
        "/api/auth/password-reset/{token}",
        # Newsletter consent and the marketing suppression list (#138).
        "/api/o/{org_slug}/people/{person_id}/newsletter",
        "/api/o/{org_slug}/people/{person_id}/newsletter/opt-out",
        "/api/o/{org_slug}/people/{person_id}/newsletter/existing-customer",
        "/api/o/{org_slug}/newsletter/suppressions",
        "/api/o/{org_slug}/newsletter/suppressions/check",
        "/api/o/{org_slug}/settings/newsletter/general",
    } == paths


def test_a_router_without_require_user_is_caught(full_app: FastAPI) -> None:
    sneaky = APIRouter()

    @sneaky.get("/companies")
    async def companies() -> list[str]:
        return []

    full_app.include_router(sneaky, prefix="/api")

    assert unprotected_routes(full_app) == [("GET", "/api/companies")]


def test_a_route_with_require_user_passes(full_app: FastAPI) -> None:
    guarded = APIRouter(dependencies=[Depends(require_user)])

    @guarded.get("/companies")
    async def companies() -> list[str]:
        return []

    full_app.include_router(guarded, prefix="/api")

    assert unprotected_routes(full_app) == []
