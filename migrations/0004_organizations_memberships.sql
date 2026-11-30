-- Organizations, memberships and the row-level security foundation (#15).
-- Runs as crm_owner. Conventions: docs/architecture/multi-tenancy.md.

-- Tighter defaults for everything created from here on:
-- - crm_app gets no DELETE on new tables. Business data is soft-deleted (R4); a table
--   that legitimately needs physical deletes grants it in its own migration, with a
--   comment saying why.
-- - New functions are not executable by PUBLIC; each one is granted explicitly.
alter default privileges for role crm_owner in schema public
    revoke delete on tables from crm_app;
-- (Not "in schema public": EXECUTE for PUBLIC is a built-in global default, and
-- per-schema default privileges can only add to the global ones, never remove.)
alter default privileges for role crm_owner
    revoke execute on functions from public;
revoke create on schema public from public;

-- The organization and user of the current transaction, set by the API per transaction
-- with set_config('app.org_id', ..., true) / set_config('app.user_id', ..., true) (#16).
-- Unset (NULL or '') means NULL, so every policy below fails closed.
create function crm_current_org_id() returns uuid
language sql stable
set search_path = pg_catalog, public
as $$ select nullif(current_setting('app.org_id', true), '')::uuid $$;

create function crm_current_user_id() returns uuid
language sql stable
set search_path = pg_catalog, public
as $$ select nullif(current_setting('app.user_id', true), '')::uuid $$;

grant execute on function crm_current_org_id() to crm_app;
grant execute on function crm_current_user_id() to crm_app;

-- Turns tenant isolation on for an org-scoped table: ENABLE + FORCE row-level security
-- (FORCE makes the owner, crm_owner, subject to the policy too) and one policy for every
-- command. Idempotent. Called from migrations only, so crm_app cannot execute it.
create function crm_enable_org_rls(tbl regclass) returns void
language plpgsql
set search_path = pg_catalog, public
as $$
begin
    execute format('alter table %s enable row level security', tbl);
    execute format('alter table %s force row level security', tbl);
    execute format('drop policy if exists org_isolation on %s', tbl);
    execute format(
        'create policy org_isolation on %s for all '
        'using (organization_id = crm_current_org_id()) '
        'with check (organization_id = crm_current_org_id())',
        tbl
    );
end
$$;

create table organizations (
    id uuid primary key default gen_random_uuid(),
    name text not null collate "sv-SE-x-icu"
        constraint organizations_name_length check (char_length(name) between 2 and 100),
    -- Lower-case ASCII only (the regex enforces it); reserved words are refused in code
    -- (crm.tenant.slug).
    slug text not null unique
        constraint organizations_slug_format check (slug ~ '^[a-z0-9][a-z0-9-]{1,38}[a-z0-9]$'),
    kind text not null default 'company'
        constraint organizations_kind check (kind in ('company', 'association', 'other')),
    default_locale text not null default 'sv'
        constraint organizations_default_locale check (default_locale in ('sv', 'en')),
    time_zone text not null default 'Europe/Stockholm',
    currency char(3) not null default 'SEK',
    accent_color text not null default 'slate'
        constraint organizations_accent_color check (
            accent_color in ('slate', 'blue', 'green', 'amber', 'red', 'violet', 'teal', 'pink')
        ),
    -- Per-section typed settings (#23).
    settings jsonb not null default '{}',
    created_at timestamptz not null default now(),
    created_by_user_id uuid references users (id),
    updated_at timestamptz not null default now(),
    updated_by_user_id uuid references users (id),
    -- Organizations are archived, never hard-deleted by the app (offboarding: #118).
    archived_at timestamptz
);

create trigger organizations_set_updated_at before update on organizations
    for each row execute function set_updated_at();

create table memberships (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references organizations (id) on delete restrict,
    user_id uuid not null references users (id) on delete restrict,
    role text not null
        constraint memberships_role check (role in ('owner', 'admin', 'member', 'read_only')),
    status text not null default 'active'
        constraint memberships_status check (status in ('active', 'deactivated')),
    -- Free text such as "Sponsoransvarig 2026".
    title text constraint memberships_title_length check (char_length(title) <= 100),
    joined_at timestamptz not null default now(),
    invited_by_user_id uuid references users (id),
    deactivated_at timestamptz,
    deactivated_by_user_id uuid references users (id),
    -- The role to restore when a deactivated member is reactivated.
    previous_role text
        constraint memberships_previous_role check (
            previous_role in ('owner', 'admin', 'member', 'read_only')
        ),
    last_seen_at timestamptz,
    created_at timestamptz not null default now(),
    created_by_user_id uuid references users (id),
    updated_at timestamptz not null default now(),
    updated_by_user_id uuid references users (id),
    -- One membership per user and organization; also the target of the composite
    -- owner/assignee foreign keys (organization_id, user_id) of business tables (#30).
    constraint memberships_organization_user_key unique (organization_id, user_id)
);

create index memberships_user_id_idx on memberships (user_id);

create trigger memberships_set_updated_at before update on memberships
    for each row execute function set_updated_at();

-- The organization the user worked in last (the org switcher's default).
alter table users
    add column last_active_organization_id uuid references organizations (id);

-- Organizations and memberships are never hard-deleted by the app. Leaving an
-- organization is a deactivation; GDPR erasure (#116) is its own audited flow.
revoke delete on organizations, memberships from crm_app;

-- organizations: scoped by id, not organization_id (listed in GLOBAL_TABLES).
alter table organizations enable row level security;
alter table organizations force row level security;

-- Visible: the current organization, and every organization the current user has a
-- membership in, active or deactivated (the org switcher and the "your membership was
-- deactivated" message). The memberships policy does not reference organizations, so
-- this subquery cannot recurse.
create policy organizations_select on organizations for select
    using (
        id = crm_current_org_id()
        or exists (
            select 1 from memberships m
            where m.organization_id = organizations.id and m.user_id = crm_current_user_id()
        )
    );
create policy organizations_update on organizations for update
    using (id = crm_current_org_id())
    with check (id = crm_current_org_id());
-- No insert policy for crm_app: organizations are created by crm_owner, through a
-- SECURITY DEFINER function (#28), a migration or an operator. FORCE puts the owner under
-- the policies too, so the owner (and the definer functions running as it) gets its own:
-- it sees every organization (slug uniqueness, platform admin) and may create them.
create policy organizations_select_by_owner on organizations for select to crm_owner
    using (true);
create policy organizations_insert_by_owner on organizations for insert to crm_owner
    with check (true);

alter table memberships enable row level security;
alter table memberships force row level security;

create policy memberships_select on memberships for select
    using (organization_id = crm_current_org_id() or user_id = crm_current_user_id());
create policy memberships_insert on memberships for insert
    with check (organization_id = crm_current_org_id());
create policy memberships_update on memberships for update
    using (organization_id = crm_current_org_id())
    with check (organization_id = crm_current_org_id());

-- Whether a slug is taken by any organization. RLS hides other organizations from
-- crm_app, so picking a free slug (crm.tenant.slug.unique_slug) asks through this
-- definer function; it reveals only whether the slug exists.
create function crm_slug_exists(candidate text) returns boolean
language sql stable security definer
set search_path = pg_catalog, public
as $$ select exists (select 1 from public.organizations where slug = candidate) $$;

revoke execute on function crm_slug_exists(text) from public;
grant execute on function crm_slug_exists(text) to crm_app;
