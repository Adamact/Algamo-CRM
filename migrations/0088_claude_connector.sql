-- The Claude connector (#391): a remote MCP server at /api/mcp that Claude (Claude Desktop,
-- claude.ai) reads the CRM through, with the CRM as its own OAuth authorization server.
-- Read-only; each member connects with their own login, so their role applies. Runs as
-- crm_owner. Docs: docs/integrations/claude-connector.md.
--
-- Clients register themselves (RFC 7591, as Claude's connectors require), a member
-- approves a client for one organization on the consent page (a grant), and the client then
-- holds an authorization code, access tokens and refresh tokens for that grant. Every code
-- and token is a random string; only its SHA-256 is stored.

-- A registered OAuth client (Claude registers one as members connect). Global: a client is
-- not tied to an organization until a member approves it. No personal data: the client's
-- own metadata (name, redirect URIs, grant types). A confidential client's secret is
-- encrypted with TOKEN_ENCRYPTION_KEYS, never stored in clear.
create table mcp_oauth_clients (
    -- A random UUID, as the MCP SDK's registration endpoint issues it. Text, because a
    -- client id arrives as any string and an unknown one must simply not be found.
    client_id text primary key
        constraint mcp_oauth_clients_client_id_format check (
            client_id ~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
        ),
    -- The registered metadata (RFC 7591) without the secret.
    metadata jsonb not null,
    client_name text
        constraint mcp_oauth_clients_client_name_length check (char_length(client_name) <= 200),
    client_secret_enc text,
    created_at timestamptz not null default now(),
    -- Activity: set when the client starts an authorization; unused clients are deleted.
    last_used_at timestamptz
);

-- Unused registrations are deleted by the cleanup job (crm_app).
grant delete on mcp_oauth_clients to crm_app;

-- An authorization request waiting for the member on the consent page, at most 10
-- minutes. Found by the SHA-256 of the random token in the consent page's URL.
create table mcp_auth_requests (
    id uuid primary key default gen_random_uuid(),
    request_hash bytea not null
        constraint mcp_auth_requests_request_hash_key unique
        constraint mcp_auth_requests_request_hash_length check (octet_length(request_hash) = 32),
    client_id text not null references mcp_oauth_clients (client_id) on delete cascade,
    redirect_uri text not null
        constraint mcp_auth_requests_redirect_uri_length check (char_length(redirect_uri) <= 2000),
    redirect_uri_provided_explicitly boolean not null,
    -- PKCE (S256 only): the challenge the token request's verifier must match.
    code_challenge text not null
        constraint mcp_auth_requests_code_challenge_format check (
            code_challenge ~ '^[A-Za-z0-9_-]{43,128}$'
        ),
    -- The client's own state, echoed back to it; opaque to the CRM.
    state text
        constraint mcp_auth_requests_state_length check (char_length(state) <= 2000),
    scopes text[] not null,
    -- RFC 8707 resource indicator, when the client sent one.
    resource text
        constraint mcp_auth_requests_resource_length check (char_length(resource) <= 2000),
    created_at timestamptz not null default now(),
    expires_at timestamptz not null,
    -- Allowed or refused: single use.
    decided_at timestamptz
);

create index mcp_auth_requests_expires_at_idx on mcp_auth_requests (expires_at);
grant delete on mcp_auth_requests to crm_app;

-- A member's approval of a client in one organization ("Anslutna appar"). Revoked by the
-- member, by an admin, by switching the connector off, by the client, or when a used code or
-- refresh token is presented again. A member who leaves, is deactivated or loses read
-- access is refused on the next request (crm.mcp.provider checks the membership each time).
create table mcp_grants (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references organizations (id) on delete restrict,
    user_id uuid not null references users (id),
    client_id text not null references mcp_oauth_clients (client_id) on delete restrict,
    -- The client's name when it was approved, for the list.
    client_name text not null
        constraint mcp_grants_client_name_length check (char_length(client_name) <= 200),
    scopes text[] not null
        constraint mcp_grants_scopes check (scopes <@ array['crm.read']::text[]),
    -- Activity, not a change: written at most once a minute, not in history.
    last_used_at timestamptz,
    revoked_at timestamptz,
    revoked_by_user_id uuid references users (id),
    revoke_reason text
        constraint mcp_grants_revoke_reason check (
            -- member/admin: "Koppla från"; client: the client revoked its own token;
            -- token_reuse: a used code or refresh token came back (RFC 6749 4.1.2,
            -- RFC 9700 4.14), so it may have been stolen.
            -- expired: no live refresh token any more (the cleanup job).
            revoke_reason in (
                'member', 'admin', 'connector_disabled', 'client', 'token_reuse', 'expired'
            )
        ),
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    updated_by_user_id uuid references users (id),
    constraint mcp_grants_organization_id_id_key unique (organization_id, id),
    constraint mcp_grants_revoked check ((revoked_at is null) = (revoke_reason is null))
);

create index mcp_grants_organization_id_user_id_idx on mcp_grants (organization_id, user_id);

-- Touching last_used_at alone leaves updated_at as it was.
create trigger mcp_grants_set_updated_at before update on mcp_grants
    for each row
    when (old.last_used_at is not distinct from new.last_used_at)
    execute function set_updated_at();

select crm_enable_org_rls('mcp_grants');
-- Approval and revocation are field history (R4); the usage timestamp is not.
select crm_track_history('mcp_grants', 'mcp_grant', exclude => '{last_used_at}');

-- Codes, access tokens and refresh tokens of a grant: the SHA-256 of each, its kind, its
-- expiry and, for a code or a refresh token, when it was used (both are single use).
-- Bookkeeping, not history; expired ones are deleted by the cleanup job.
create table mcp_tokens (
    token_hash bytea primary key
        constraint mcp_tokens_token_hash_length check (octet_length(token_hash) = 32),
    organization_id uuid not null references organizations (id) on delete restrict,
    grant_id uuid not null,
    kind text not null
        constraint mcp_tokens_kind check (kind in ('code', 'access', 'refresh')),
    scopes text[] not null,
    expires_at timestamptz not null,
    used_at timestamptz,
    -- An authorization code only: what the token request must repeat.
    code_challenge text,
    redirect_uri text,
    redirect_uri_provided_explicitly boolean,
    resource text,
    created_at timestamptz not null default now(),
    constraint mcp_tokens_grant_fkey foreign key (organization_id, grant_id)
        references mcp_grants (organization_id, id) on delete cascade,
    constraint mcp_tokens_code_fields check (
        (kind = 'code') = (code_challenge is not null and redirect_uri is not null)
    )
);

create index mcp_tokens_organization_id_grant_id_idx on mcp_tokens (organization_id, grant_id);
create index mcp_tokens_expires_at_idx on mcp_tokens (expires_at);

select crm_enable_org_rls('mcp_tokens');
grant delete on mcp_tokens to crm_app;

-- FORCE binds the owner too; the lookup below runs as the owner before any organization
-- context exists.
create policy mcp_grants_lookup_by_owner on mcp_grants for select to crm_owner
    using (true);
create policy mcp_tokens_lookup_by_owner on mcp_tokens for select to crm_owner
    using (true);

-- Resolve a code or token of the Claude connector (#391) before any organization context
-- exists, by its hash. Returns only what the check needs; `live` is false once the grant is
-- revoked, the organization archived or the connector switched off there. The caller then
-- sets the organization and checks the membership under row-level security as crm_app.
create function crm_lookup_mcp_token(p_hash bytea)
returns table (
    grant_id uuid,
    organization_id uuid,
    user_id uuid,
    client_id text,
    kind text,
    scopes text[],
    expires_at timestamptz,
    used_at timestamptz,
    code_challenge text,
    redirect_uri text,
    redirect_uri_provided_explicitly boolean,
    resource text,
    live boolean
)
language sql stable security definer
set search_path = pg_catalog, public
as $$
    select t.grant_id, t.organization_id, g.user_id, g.client_id, t.kind, t.scopes,
           t.expires_at, t.used_at, t.code_challenge, t.redirect_uri,
           t.redirect_uri_provided_explicitly, t.resource,
           g.revoked_at is null
               and o.archived_at is null
               and coalesce((o.settings -> 'claudeConnector' ->> 'enabled')::boolean, false)
    from public.mcp_tokens t
    join public.mcp_grants g on g.id = t.grant_id and g.organization_id = t.organization_id
    join public.organizations o on o.id = t.organization_id
    where t.token_hash = p_hash
$$;

revoke execute on function crm_lookup_mcp_token(bytea) from public;
grant execute on function crm_lookup_mcp_token(bytea) to crm_app;

-- The hourly cleanup (crm.worker.jobs.cleanup_auth, as crm_app) without an organization
-- context: delete codes and tokens that expired more than a day ago, and registrations
-- unused for a week that no grant refers to. Returns the number of rows deleted.
create policy mcp_tokens_purge_by_owner on mcp_tokens for delete to crm_owner
    using (true);

create function crm_purge_mcp(p_now timestamptz) returns int
language plpgsql security definer
set search_path = pg_catalog, public
as $$
declare
    tokens_deleted int;
    clients_deleted int;
begin
    delete from public.mcp_tokens where expires_at < p_now - interval '1 day';
    get diagnostics tokens_deleted = row_count;
    delete from public.mcp_oauth_clients c
    where coalesce(c.last_used_at, c.created_at) < p_now - interval '7 days'
      and not exists (select 1 from public.mcp_grants g where g.client_id = c.client_id);
    get diagnostics clients_deleted = row_count;
    return tokens_deleted + clients_deleted;
end
$$;

revoke execute on function crm_purge_mcp(timestamptz) from public;
grant execute on function crm_purge_mcp(timestamptz) to crm_app;

-- Grants that can no longer be used (no unused, unexpired refresh token) a day after they
-- were created: the cleanup job revokes each in its organization ('expired'), so
-- "Anslutna appar" lists only connections that still work. Ids only.
create function crm_stale_mcp_grants(p_now timestamptz)
returns table (organization_id uuid, grant_id uuid)
language sql stable security definer
set search_path = pg_catalog, public
as $$
    select g.organization_id, g.id
    from public.mcp_grants g
    where g.revoked_at is null
      and g.created_at < p_now - interval '1 day'
      and not exists (
          select 1 from public.mcp_tokens t
          where t.grant_id = g.id and t.kind = 'refresh' and t.used_at is null
            and t.expires_at > p_now
      )
$$;

revoke execute on function crm_stale_mcp_grants(timestamptz) from public;
grant execute on function crm_stale_mcp_grants(timestamptz) to crm_app;
