"""HTTP API: one router module per area, all mounted under /api.

Protected by default: every router is included in `protected` (which depends on
`require_user`) unless its routes are listed in PUBLIC_ROUTES. A new area router goes into
`build_api_router` under `protected`; an org-scoped area uses
`crm.tenant.routing.org_router()` (see docs/architecture/multi-tenancy.md).
tests/unit/test_route_protection.py fails on any route outside PUBLIC_ROUTES that does
not depend on `require_user`.
"""

import functools

from fastapi import APIRouter, Depends

from crm.api import (
    admin_organizations,
    admin_users,
    attachments,
    audit_log,
    auth,
    auth_google,
    auth_microsoft,
    calendar,
    claude_connector,
    companies,
    contact_email_backfill,
    contact_outreach,
    csp_report,
    custom_fields,
    dashboard,
    deals,
    deals_board,
    dpa,
    duplicate_pairs,
    duplicates,
    email_drafts,
    email_templates,
    export,
    favorites,
    field_options,
    follow_up_actions,
    follow_up_bulk,
    follow_up_drafts,
    follow_up_queue,
    follow_up_recompute,
    gdpr,
    handover,
    health,
    import_mappings,
    imports,
    inbound_forms,
    integrations_fortnox,
    invitations,
    invite_public,
    mail_admin_consent,
    mail_compose,
    mail_connect,
    mail_exclusions,
    mail_folders,
    mail_google,
    mail_imap,
    mail_sync,
    me_notices,
    me_organizations,
    me_preferences,
    me_sessions,
    meetings,
    members,
    merge,
    meta,
    newsletter_consent,
    newsletter_signup_settings,
    notes,
    notifications,
    obligations,
    onboarding,
    org_context,
    org_settings,
    outreach_batches,
    outreach_events,
    outreach_log,
    ownership,
    password_reset,
    people,
    pipelines,
    privacy,
    public_newsletter_signup,
    quick_add,
    quotes,
    record_emails,
    record_list,
    records,
    retention,
    search,
    settings_api_keys,
    settings_calendar,
    settings_dashboard,
    settings_follow_ups,
    settings_goals,
    settings_inbound,
    settings_newsletter_esp,
    settings_webhooks,
    sponsorship,
    stage_suggestions,
    support_access,
    tags,
    tasks,
    test_login,
    timeline,
    trash,
    views,
    webhooks_esp,
    webhooks_graph,
)
from crm.auth.deps import require_user
from crm.security.ratelimit import rate_limit

# (method, path) pairs reachable without a session. Keep this list short.
PUBLIC_ROUTES: frozenset[tuple[str, str]] = frozenset(
    {
        ("GET", "/api/health"),
        # Browsers send CSP violation reports without a session (#103); logs only.
        ("POST", "/api/csp-report"),
        # Microsoft Graph change notifications (#84): verified per notification by the
        # subscription's clientState, rate limited, never trusted beyond "sync this mailbox".
        ("POST", "/api/webhooks/graph/mail"),
        ("POST", "/api/webhooks/graph/lifecycle"),
        # A website's form submissions (#123): verified by the endpoint's HMAC signature,
        # rate limited per IP and per endpoint; it only stores the submission.
        ("POST", "/api/inbound/forms/{endpoint_id}"),
        # The organization's ESP (#142): verified by the connection's bearer token (stored
        # hashed), rate limited per IP and per connection; it only stores the events.
        ("POST", "/api/webhooks/esp/{connection_id}"),
        # A website's newsletter signups (#143): verified by the endpoint's HMAC signature,
        # rate limited per IP, per endpoint and per address; it only stores the signup.
        ("POST", "/api/public/newsletter/signup/{endpoint_id}"),
        ("GET", "/api/auth/options"),
        ("POST", "/api/auth/login"),
        # Only mounted when test login is enabled (crm.api.auth.test_login_enabled).
        ("POST", "/api/test/login"),
        # Sign in with Microsoft (#7).
        ("GET", "/api/auth/microsoft/start"),
        ("GET", "/api/auth/microsoft/callback"),
        # Sign in with Google (#124), the same pattern.
        ("GET", "/api/auth/google/start"),
        ("GET", "/api/auth/google/callback"),
        # Joining through an invitation and admin-made reset links (#25), rate limited.
        ("GET", "/api/invitations/{token}"),
        ("POST", "/api/invitations/{token}/register"),
        ("GET", "/api/invitations/{token}/microsoft"),
        ("POST", "/api/auth/password-reset/{token}"),
        # Admin consent for locked-down tenants (#71): the link helper for people who
        # cannot even sign in, and Microsoft's redirect to an administrator who is not
        # a CRM user. Both rate limited.
        ("POST", "/api/public/mail/admin-consent-link"),
        ("GET", "/api/mail/microsoft/admin-consent/callback"),
    }
)


@functools.cache
def build_api_router(*, with_test_login: bool) -> APIRouter:
    """Every /api route. Building it analyses each route's dependencies and parameters,
    about a second of work, and its only input is whether test login is mounted
    (`crm.api.auth.test_login_enabled`). So it is built once per process and value, and
    shared by every app `create_app` makes: the test suite makes one per test (#368).
    Nothing that changes per app (settings, state, dependency overrides) may be read
    while building; anything that can change is read per request."""
    public = APIRouter()
    public.include_router(health.router)
    public.include_router(csp_report.router)
    public.include_router(webhooks_esp.router)
    public.include_router(webhooks_graph.router)
    public.include_router(inbound_forms.router)
    public.include_router(public_newsletter_signup.router)
    public.include_router(auth.public_router)
    public.include_router(auth_microsoft.router)
    public.include_router(auth_google.router)
    public.include_router(invite_public.public_router)
    public.include_router(password_reset.router)
    public.include_router(mail_admin_consent.public_router)
    if with_test_login:
        public.include_router(test_login.router)

    # Every authenticated request also counts against `api_default` (600/min per user, #109).
    protected = APIRouter(dependencies=[Depends(require_user), Depends(rate_limit("api_default"))])
    protected.include_router(auth.router)
    protected.include_router(me_organizations.router)
    protected.include_router(me_sessions.router)
    # Dismissed platform notices, such as the sub-processor change banner (#114).
    protected.include_router(me_notices.router)
    protected.include_router(me_preferences.router)
    # Microsoft's redirect after connecting a mailbox (#69): session only, no org path.
    protected.include_router(mail_connect.callback_router)
    protected.include_router(mail_google.callback_router)
    protected.include_router(integrations_fortnox.callback_router)
    protected.include_router(integrations_fortnox.admin_router)
    # The Claude connector's consent page (#391): session only, no org path.
    protected.include_router(claude_connector.consent_router)
    protected.include_router(invite_public.router)
    # Platform admin only (404 for everyone else).
    protected.include_router(admin_organizations.router)
    protected.include_router(admin_users.router)
    # Org-scoped areas (crm.tenant.routing.org_router): /api/o/{org_slug}/...
    protected.include_router(org_context.router)
    protected.include_router(timeline.router)
    protected.include_router(record_emails.router)
    protected.include_router(meetings.router)
    protected.include_router(stage_suggestions.router)
    protected.include_router(meta.router)
    protected.include_router(records.router)
    protected.include_router(trash.router)
    protected.include_router(audit_log.router)
    protected.include_router(org_settings.router)
    protected.include_router(onboarding.router)
    protected.include_router(members.router)
    protected.include_router(support_access.router)
    protected.include_router(mail_connect.router)
    protected.include_router(mail_admin_consent.router)
    protected.include_router(mail_exclusions.router)
    protected.include_router(mail_folders.router)
    protected.include_router(mail_sync.router)
    protected.include_router(mail_imap.router)
    protected.include_router(mail_google.router)
    protected.include_router(claude_connector.router)
    protected.include_router(handover.router)
    protected.include_router(invitations.router)
    protected.include_router(ownership.router)
    protected.include_router(field_options.router)
    protected.include_router(tags.router)
    protected.include_router(duplicates.router)
    protected.include_router(duplicate_pairs.router)
    protected.include_router(companies.router)
    protected.include_router(people.router)
    protected.include_router(privacy.router)
    protected.include_router(dpa.router)
    protected.include_router(settings_inbound.router)
    protected.include_router(settings_newsletter_esp.router)
    protected.include_router(newsletter_signup_settings.router)
    protected.include_router(settings_webhooks.router)
    protected.include_router(integrations_fortnox.router)
    protected.include_router(gdpr.router)
    protected.include_router(retention.router)
    protected.include_router(quick_add.router)
    protected.include_router(contact_email_backfill.router)
    protected.include_router(pipelines.router)
    # Before deals.router: /deals/board must not match /deals/{deal_id}.
    protected.include_router(deals_board.router)
    protected.include_router(deals.router)
    protected.include_router(record_list.router)
    protected.include_router(notes.router)
    protected.include_router(views.router)
    protected.include_router(favorites.router)
    protected.include_router(tasks.router)
    protected.include_router(settings_calendar.router)
    protected.include_router(settings_follow_ups.router)
    protected.include_router(settings_dashboard.router)
    protected.include_router(settings_goals.router)
    # Inställningar → API (#135); the public API itself is mounted by crm.main at /api/v1.
    protected.include_router(settings_api_keys.router)
    protected.include_router(follow_up_recompute.router)
    protected.include_router(outreach_log.router)
    protected.include_router(calendar.router)
    protected.include_router(search.router)
    protected.include_router(sponsorship.router)
    protected.include_router(quotes.router)
    protected.include_router(attachments.router)
    protected.include_router(outreach_batches.router)
    protected.include_router(obligations.router)
    protected.include_router(custom_fields.router)
    protected.include_router(merge.router)
    protected.include_router(email_templates.router)
    protected.include_router(email_drafts.router)
    protected.include_router(mail_compose.router)
    protected.include_router(outreach_events.router)
    protected.include_router(newsletter_consent.router)
    protected.include_router(contact_outreach.router)
    # Before follow_up_actions.router: /follow-ups/queue and /follow-ups/bulk are not ids.
    protected.include_router(follow_up_queue.router)
    protected.include_router(notifications.router)
    protected.include_router(follow_up_bulk.router)
    protected.include_router(follow_up_drafts.router)
    protected.include_router(follow_up_actions.router)
    protected.include_router(imports.router)
    protected.include_router(export.router)
    protected.include_router(import_mappings.router)
    protected.include_router(dashboard.router)

    api = APIRouter()
    api.include_router(public)
    api.include_router(protected)
    return api
