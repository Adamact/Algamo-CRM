-- Sign in with Microsoft (#7): single-use OAuth states and linked external identities.
-- Both tables are global (not organization-scoped); they are listed in GLOBAL_TABLES in
-- src/crm/core/db_tables.py. Runs as crm_owner.

-- One row per started OAuth flow. The signed `state` parameter carries a random nonce;
-- only its SHA-256 is stored. The callback marks the row used in the same transaction that
-- signs the user in, so a state works once. Expired rows are deleted by the worker's
-- cleanup_auth job (#14).
create table oauth_states (
    id uuid primary key default gen_random_uuid(),
    nonce_hash bytea not null unique,
    purpose text not null check (purpose in ('sign_in', 'connect_mailbox')),
    -- PKCE verifier, needed for the token exchange; useless without the authorization code.
    code_verifier text not null,
    return_to text not null check (char_length(return_to) <= 2000),
    created_at timestamptz not null default now(),
    expires_at timestamptz not null,
    used_at timestamptz
);

create index oauth_states_expires_at_idx on oauth_states (expires_at);

-- New tables give crm_app no DELETE (0004). States are short-lived bookkeeping, not
-- history: the cleanup_auth job (#14, running as crm_app) deletes expired ones.
grant delete on oauth_states to crm_app;

-- A Microsoft account linked to a CRM user, bound to tenant id + object id (never to the
-- email claim alone). A user may have several (work and personal account).
create table user_identities (
    id uuid primary key default gen_random_uuid(),
    user_id uuid not null references users (id),
    provider text not null check (provider in ('microsoft')),
    tenant_id text not null,
    object_id text not null,
    -- The verified email that matched the user when the identity was linked.
    email_at_link text not null,
    created_at timestamptz not null default now(),
    last_login_at timestamptz,
    unique (provider, tenant_id, object_id)
);

create index user_identities_user_id_idx on user_identities (user_id);

-- Identities are kept as the history of how a user signed in, so crm_app gets no DELETE
-- (the default since 0004); unlinking is a later, audited flow.
