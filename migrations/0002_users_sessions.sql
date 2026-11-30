-- Own authentication (#8): users, server-side sessions and login-failure throttling.
-- All three tables are global (not organization-scoped); they are listed in
-- GLOBAL_TABLES in src/crm/core/db_tables.py. Runs as crm_owner.

create table users (
    id uuid primary key default gen_random_uuid(),
    -- Stored normalized with crm.core.text.normalize_email (trimmed, NFC, lower-case).
    email text not null unique,
    display_name text not null collate "sv-SE-x-icu",
    -- argon2id hash; null means the user can only sign in with Microsoft.
    password_hash text,
    locale text not null default 'sv' check (locale in ('sv', 'en')),
    is_active boolean not null default true,
    last_login_at timestamptz,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    constraint users_display_name_not_blank check (btrim(display_name) <> '')
);

create trigger users_set_updated_at before update on users
    for each row execute function set_updated_at();

-- Users are deactivated, never deleted by the app (R4). GDPR erasure (SEC epic) runs
-- as the schema owner through its own audited flow.
revoke delete on users from crm_app;

create table user_sessions (
    id uuid primary key default gen_random_uuid(),
    user_id uuid not null references users (id),
    -- SHA-256 of the session token; the token itself is never stored.
    token_hash bytea not null unique,
    auth_method text not null check (auth_method in ('password', 'microsoft', 'test')),
    created_at timestamptz not null default now(),
    last_seen_at timestamptz not null default now(),
    -- Absolute lifetime (30 days from creation).
    expires_at timestamptz not null,
    revoked_at timestamptz,
    user_agent text check (char_length(user_agent) <= 200)
);

create index user_sessions_user_id_idx on user_sessions (user_id);

-- Sessions are revoked, never deleted by the app.
revoke delete on user_sessions from crm_app;

create table auth_login_failures (
    id uuid primary key default gen_random_uuid(),
    -- Keyed HMAC-SHA256 of the normalized email and of the client IP; never plaintext.
    email_hash bytea not null,
    ip_hash bytea not null,
    created_at timestamptz not null default now()
);

create index auth_login_failures_email_idx on auth_login_failures (email_hash, created_at);
create index auth_login_failures_ip_idx on auth_login_failures (ip_hash, created_at);
create index auth_login_failures_created_idx on auth_login_failures (created_at);
