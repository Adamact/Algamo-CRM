-- Support access (#33): an organization's owner grants the platform admin temporary,
-- audited access ("Ge supportåtkomst"). Runs as crm_owner.
--
-- The platform admin has no membership, so RLS hides the organization from them. Each of
-- their requests asks crm_support_access() (a definer function) whether an active grant
-- exists; the API then works in the organization as an ordinary org context with the
-- grant's level, and every transaction carries actor_type 'support'.

create table support_access_grants (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references organizations (id) on delete restrict,
    -- A platform admin (PLATFORM_ADMIN_USER_IDS), never a member: checked by the API.
    granted_to_user_id uuid not null references users (id),
    -- An owner of the organization.
    granted_by_user_id uuid not null references users (id),
    level text not null
        constraint support_access_grants_level check (level in ('read_only', 'read_write')),
    starts_at timestamptz not null default now(),
    expires_at timestamptz not null,
    reason text not null
        constraint support_access_grants_reason_length check (char_length(reason) between 1 and 500),
    revoked_at timestamptz,
    revoked_by_user_id uuid references users (id),
    -- The first request made with the grant (support.session_started is written then).
    session_started_at timestamptz,
    -- support.expired was written by the support_access_expiry job.
    expired_logged_at timestamptz,
    created_at timestamptz not null default now(),
    created_by_user_id uuid references users (id),
    updated_at timestamptz not null default now(),
    updated_by_user_id uuid references users (id),
    constraint support_access_grants_organization_id_id_key unique (organization_id, id),
    -- At most 24 hours (the UI offers 1, 2, 8 and 24).
    constraint support_access_grants_duration check (
        expires_at > starts_at and expires_at <= starts_at + interval '24 hours'
    ),
    constraint support_access_grants_revoked check (
        (revoked_at is null) = (revoked_by_user_id is null)
    )
);

create index support_access_grants_organization_id_created_at_idx
    on support_access_grants (organization_id, created_at desc);
-- The per-request lookup and the platform admin's org switcher.
create index support_access_grants_active_idx
    on support_access_grants (granted_to_user_id, expires_at) where revoked_at is null;
-- The expiry job.
create index support_access_grants_expiry_idx
    on support_access_grants (expires_at)
    where revoked_at is null and expired_logged_at is null;

create trigger support_access_grants_set_updated_at before update on support_access_grants
    for each row execute function set_updated_at();

select crm_enable_org_rls('support_access_grants');
-- Grants are revoked or expire, never deleted: the trigger also blocks a hard delete.
select crm_track_history('support_access_grants', 'support_access_grant');

-- FORCE puts the definer functions below (running as crm_owner) under RLS too.
create policy support_access_grants_select_by_owner on support_access_grants
    for select to crm_owner using (true);

-- The organization and the active grant of a platform admin, or no row: called on every
-- request the platform admin makes in an organization they are not a member of, before
-- any organization context exists. Returns the newest-expiring grant when several are
-- active. Time comes from the caller (crm.core.clock), so tests can freeze it.
create function crm_support_access(p_user_id uuid, p_slug text, p_now timestamptz)
returns table (
    id uuid, name text, slug text, kind text, default_locale text, time_zone text,
    currency text, accent_color text, org_status text, offboarding_scheduled_at timestamptz,
    grant_id uuid, level text, expires_at timestamptz, session_started_at timestamptz
)
language sql stable security definer
set search_path = pg_catalog, public
as $$
    select o.id, o.name::text, o.slug, o.kind, o.default_locale, o.time_zone,
           o.currency::text, o.accent_color, o.status, o.offboarding_scheduled_at,
           g.id, g.level, g.expires_at, g.session_started_at
    from public.organizations o
    join public.support_access_grants g on g.organization_id = o.id
    where o.slug = p_slug and o.archived_at is null
      and g.granted_to_user_id = p_user_id
      and g.revoked_at is null and g.starts_at <= p_now and g.expires_at > p_now
    order by g.expires_at desc
    limit 1
$$;
revoke all on function crm_support_access(uuid, text, timestamptz) from public;
grant execute on function crm_support_access(uuid, text, timestamptz) to crm_app;

-- The organizations a platform admin has an active grant in (the switcher's
-- "Supportåtkomst" group): names and slugs only.
create function crm_support_orgs(p_user_id uuid, p_now timestamptz)
returns table (id uuid, name text, slug text, level text, expires_at timestamptz)
language sql stable security definer
set search_path = pg_catalog, public
as $$
    select distinct on (o.id) o.id, o.name::text, o.slug, g.level, g.expires_at
    from public.organizations o
    join public.support_access_grants g on g.organization_id = o.id
    where o.archived_at is null
      and g.granted_to_user_id = p_user_id
      and g.revoked_at is null and g.starts_at <= p_now and g.expires_at > p_now
    order by o.id, g.expires_at desc
$$;
revoke all on function crm_support_orgs(uuid, timestamptz) from public;
grant execute on function crm_support_orgs(uuid, timestamptz) to crm_app;

-- The organizations with a grant that ran out and whose support.expired is not yet
-- written (the support_access_expiry job): ids only.
create function crm_support_expiry_orgs(p_now timestamptz) returns setof uuid
language sql stable security definer
set search_path = pg_catalog, public
as $$
    select distinct g.organization_id from public.support_access_grants g
    where g.revoked_at is null and g.expired_logged_at is null and g.expires_at <= p_now
    order by 1
$$;
revoke all on function crm_support_expiry_orgs(timestamptz) from public;
grant execute on function crm_support_expiry_orgs(timestamptz) to crm_app;
