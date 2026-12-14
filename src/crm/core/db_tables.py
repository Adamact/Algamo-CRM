"""Tables that are deliberately NOT scoped to an organization.

Every other table must have `organization_id uuid not null` and row-level security (R3).
The tenant isolation suite (#20) fails on any table without `organization_id` that is not
listed here. Adding a table here needs a reason in the PR.
"""

GLOBAL_TABLES: frozenset[str] = frozenset(
    {
        # Migration bookkeeping (crm db-migrate).
        "schema_migrations",
        # Own authentication (#8): a person can belong to several organizations, so users
        # and their sessions are global; login throttling is keyed by hashed email and IP.
        "users",
        "user_sessions",
        "auth_login_failures",
        # Progressive login lockout per hashed email (#107).
        "auth_login_locks",
        # Organizations (#15) are scoped by their own id (RLS: the current organization
        # plus those the current user is a member of), not by organization_id.
        "organizations",
        # Admin-made password reset links (#25); users are global.
        "password_reset_tokens",
        # Sign in with Microsoft (#7): identities belong to a user, not an organization;
        # OAuth states exist before anyone is signed in.
        "user_identities",
        "oauth_states",
        # The Claude connector (#391): OAuth clients register before any organization is
        # chosen (their own metadata, no personal data), and an authorization request
        # waits on the consent page before the member picks one. Grants and tokens are
        # org-scoped.
        "mcp_oauth_clients",
        "mcp_auth_requests",
        # Mailbox connections (#67) belong to a user, not an organization: one consent, one
        # token and one sync per mailbox. They hold identity, status and encrypted tokens,
        # never business data, and their own RLS policy limits crm_app to the current
        # user's rows (app.user_id). What an organization sees goes through the org-scoped
        # mail_account_org_links.
        "mail_accounts",
        "mail_account_credentials",
        # Graph cursor URLs per mailbox and folder (#76), user-level like mail_accounts.
        "mail_sync_cursors",
        # Where the IMAP poll of each folder stands (#126), user-level like
        # mail_sync_cursors: UIDVALIDITY, the last UID seen, a status and times.
        "imap_sync_states",
        # Where the Gmail metadata sync of each mailbox stands (#125), user-level like
        # mail_sync_cursors: a history id, a status and times.
        "gmail_sync_states",
        # Calendar delta links and sync state per mailbox (#127), user-level like
        # mail_sync_cursors: encrypted Graph URLs, a status and times.
        "calendar_sync_states",
        # Graph change-notification subscriptions per mailbox folder (#84), user-level
        # like mail_accounts: ids, expiry and the hash of a secret.
        "mail_subscriptions",
        # When each scheduled job last ran (#105): job names and times, no personal data.
        "job_heartbeats",
        # Which tables a GDPR erasure may hard-delete from (#116): table names only,
        # owner-managed, read-only for crm_app.
        "gdpr_erasable_tables",
        # The tombstone of an offboarded organization (#118): its old id as
        # purged_org_id (so the zero-rows scan after a purge stays meaningful), a hash of
        # the name, dates, the operator's label and row counts. No personal data.
        "org_offboarding_log",
        # Platform notices a user has dismissed (#114), such as the sub-processor change
        # banner: user-scoped like mail_accounts (RLS user_id = app.user_id), a notice key
        # and a time, no business data.
        "user_notice_dismissals",
    }
)
