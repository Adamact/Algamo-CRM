"""Tables that are deliberately NOT scoped to an organization.

Every other table must have `organization_id uuid not null` and row-level security (R3).
The tenant isolation suite (#20) fails on any table without `organization_id` that is not
listed here. Adding a table here needs a reason in the PR.
"""

GLOBAL_TABLES: frozenset[str] = frozenset(
    {
        # Migration bookkeeping (crm db-migrate).
        "schema_migrations",
        # Added by later issues: users, user_sessions, user_identities, oauth_states,
        # auth_login_failures (#8) and organizations (#15).
    }
)
