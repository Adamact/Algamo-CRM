-- Integration connections (#129): an organization's OAuth connection to an outside system,
-- first Fortnox (read only, Älgamo's own organization behind a platform-admin flag).
-- Runs as crm_owner.
--
-- One row per organization and provider. Disconnecting clears the tokens and sets
-- `disconnected`; the row stays, so the history shows who connected and disconnected
-- when, and a new connection reuses it. The tokens are encrypted with the shared Fernet
-- keyring (#108), bound to their row and column, and never in the field history.

create table integration_connections (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references organizations (id),
    provider text not null
        constraint integration_connections_provider check (provider in ('fortnox')),
    -- The company the tokens belong to, as the provider reports it ("Ansluten till …").
    external_tenant_name text
        constraint integration_connections_tenant_name_length check (
            char_length(external_tenant_name) <= 200
        ),
    external_tenant_id text
        constraint integration_connections_tenant_id_length check (
            char_length(external_tenant_id) <= 50
        ),
    access_token_enc text,
    refresh_token_enc text,
    access_expires_at timestamptz,
    -- The last successful refresh (or the connection itself): the keep-alive job warns when
    -- it is older than 7 days.
    refresh_last_rotated_at timestamptz,
    scopes text[] not null default '{}',
    connected_by_user_id uuid references users (id),
    connected_at timestamptz,
    status text not null default 'active'
        constraint integration_connections_status check (
            status in ('active', 'auth_failed', 'disconnected')
        ),
    -- A short code (`invalid_grant`, `refresh_failed`), never a provider message or token.
    last_error text
        constraint integration_connections_last_error_length check (char_length(last_error) <= 100),
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    created_by_user_id uuid references users (id),
    updated_by_user_id uuid references users (id),
    deleted_at timestamptz,
    deleted_by_user_id uuid references users (id),
    -- An active connection always has its tokens; a disconnected one never does.
    constraint integration_connections_tokens check (
        (status = 'disconnected' and access_token_enc is null and refresh_token_enc is null)
        or (status <> 'disconnected' and access_token_enc is not null
            and refresh_token_enc is not null)
    )
);

create unique index integration_connections_org_provider_key
    on integration_connections (organization_id, provider) where deleted_at is null;
create trigger integration_connections_set_updated_at before update on integration_connections
    for each row execute function set_updated_at();
select crm_enable_org_rls('integration_connections');
-- Status, last error, the connected company and who connected are in the field history.
-- The tokens are not, and neither are the expiry and rotation times, which change with
-- every refresh.
select crm_track_history(
    'integration_connections',
    'integration_connection',
    array['access_token_enc', 'refresh_token_enc', 'access_expires_at', 'refresh_last_rotated_at']
);
-- crm_track_history also blocks hard deletes: a connection is disconnected, never deleted.

-- The keep-alive job's work list (ids only): organizations with a Fortnox connection that
-- is not disconnected. The definer (crm_owner) gets a read-only policy for it; the function
-- returns organization ids only, never a token.
create policy integration_connections_definer on integration_connections for select
    to crm_owner using (true);
create function crm_integration_connection_orgs(p_provider text) returns setof uuid
language sql stable security definer
set search_path = pg_catalog, public
as $$
    select c.organization_id from public.integration_connections c
    where c.provider = p_provider and c.status <> 'disconnected' and c.deleted_at is null
$$;
revoke all on function crm_integration_connection_orgs(text) from public;
grant execute on function crm_integration_connection_orgs(text) to crm_app;

-- "Anslut Fortnox": its OAuth flow uses the signed, single-use state of #7.
alter table oauth_states drop constraint oauth_states_purpose_check;
alter table oauth_states add constraint oauth_states_purpose_check
    check (purpose in ('sign_in', 'connect_mailbox', 'invite', 'connect_fortnox'));
