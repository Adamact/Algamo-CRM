-- API keys for the read-only public REST API (#135). Runs as crm_owner.
-- Conventions: docs/architecture/multi-tenancy.md; the API itself: docs/public-api.md.
--
-- A key is `algcrm_<prefix>_<secret>`: an 8-character prefix that identifies the row and
-- is shown in Inställningar → API, and 32 random bytes in base62. Only the SHA-256 of the
-- whole key is stored (the key has 256 bits of entropy, so a plain hash is enough); the
-- key itself is shown once, when it is created, and never stored or logged.
--
-- Keys belong to the organization, not to the person who created it: a key keeps working
-- when its creator leaves, until an admin revokes it.

create table api_keys (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references organizations (id) on delete restrict,
    name text not null collate "sv-SE-x-icu"
        constraint api_keys_name_length check (char_length(btrim(name)) between 1 and 100),
    -- Unique across organizations: a request names its key by the prefix alone.
    key_prefix text not null
        constraint api_keys_key_prefix_key unique
        constraint api_keys_key_prefix_format check (key_prefix ~ '^[0-9A-Za-z]{8}$'),
    -- SHA-256 of the full key; never shown, never in history (excluded below).
    key_hash bytea not null
        constraint api_keys_key_hash_key unique
        constraint api_keys_key_hash_length check (octet_length(key_hash) = 32),
    -- `read`, optionally with `write`. `write` is only honoured once the write endpoints
    -- exist (#136); every /api/v1 route is GET today.
    scopes text[] not null
        constraint api_keys_scopes check (
            'read' = any (scopes) and scopes <@ array['read', 'write']::text[]
        ),
    expires_at timestamptz,
    -- Activity, not a change to the key: written at most once a minute, not in history.
    last_used_at timestamptz,
    revoked_at timestamptz,
    revoked_by_user_id uuid references users (id),
    created_at timestamptz not null default now(),
    created_by_user_id uuid references users (id),
    updated_at timestamptz not null default now(),
    updated_by_user_id uuid references users (id),
    deleted_at timestamptz,
    deleted_by_user_id uuid references users (id),
    constraint api_keys_organization_id_id_key unique (organization_id, id)
);

create index api_keys_organization_id_deleted_at_idx
    on api_keys (organization_id, deleted_at);

-- Touching last_used_at alone leaves updated_at as it was.
create trigger api_keys_set_updated_at before update on api_keys
    for each row
    when (old.last_used_at is not distinct from new.last_used_at)
    execute function set_updated_at();

select crm_enable_org_rls('api_keys');
-- Creation, renames and revocation are field history (R4); the hash and the usage
-- timestamp are not.
select crm_track_history('api_keys', 'api_key', exclude => '{key_hash,last_used_at}');

-- FORCE binds the owner too; the lookup below runs as the owner before any organization
-- context exists, so the owner may read api_keys.
create policy api_keys_lookup_by_owner on api_keys for select to crm_owner
    using (true);

-- Resolve the key of a public API request (#135) before any organization context
-- exists. Returns only what the check needs: the API compares the hash in constant time,
-- checks revocation and expiry, then sets the organization (SET LOCAL) and continues
-- under row-level security as crm_app. A deleted key or an archived organization is
-- reported as revoked.
create function crm_lookup_api_key(p_prefix text)
returns table (
    id uuid,
    organization_id uuid,
    key_hash bytea,
    scopes text[],
    expires_at timestamptz,
    revoked_at timestamptz
)
language sql stable security definer
set search_path = pg_catalog, public
as $$
    select k.id, k.organization_id, k.key_hash, k.scopes, k.expires_at,
           coalesce(k.revoked_at, k.deleted_at, o.archived_at)
    from public.api_keys k
    join public.organizations o on o.id = k.organization_id
    where k.key_prefix = p_prefix
$$;

revoke execute on function crm_lookup_api_key(text) from public;
grant execute on function crm_lookup_api_key(text) to crm_app;
