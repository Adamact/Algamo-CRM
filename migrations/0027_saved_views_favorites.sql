-- Saved views and favorites (#43). Runs as crm_owner.

-- A saved table or kanban setup. Shared views (visibility 'organization') are seen by the
-- whole organization; private ones only by their owner (API and timeline guard, #43).
create table saved_views (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references organizations (id) on delete restrict,
    object_type text not null
        constraint saved_views_object_type_check check (object_type in ('company', 'person', 'deal')),
    name text not null constraint saved_views_name_length check (length(btrim(name)) between 1 and 100),
    layout text not null default 'table'
        constraint saved_views_layout_check check (layout in ('table', 'kanban')),
    visibility text not null
        constraint saved_views_visibility_check check (visibility in ('organization', 'private')),
    is_system boolean not null default false,
    position integer,
    -- Validated by crm.kunder.view_config (version 1).
    config jsonb not null,
    created_at timestamptz not null default now(),
    created_by_user_id uuid references users (id),
    updated_at timestamptz not null default now(),
    updated_by_user_id uuid references users (id),
    deleted_at timestamptz,
    deleted_by_user_id uuid references users (id),
    constraint saved_views_organization_id_id_key unique (organization_id, id)
);

-- Seeded views have no owner (seeding runs before the first membership exists); a private
-- view always has one, and system views are always shared.
select crm_add_owner_column('saved_views');
alter table saved_views
    add constraint saved_views_private_owner_check
        check (visibility = 'organization' or owner_user_id is not null),
    add constraint saved_views_system_shared_check
        check (not is_system or visibility = 'organization');

create unique index saved_views_shared_name_key
    on saved_views (organization_id, object_type, lower(name))
    where visibility = 'organization' and deleted_at is null;
create unique index saved_views_private_name_key
    on saved_views (organization_id, owner_user_id, object_type, lower(name))
    where visibility = 'private' and deleted_at is null;
create index saved_views_organization_id_deleted_at_idx on saved_views (organization_id, deleted_at);

create trigger saved_views_set_updated_at before update on saved_views
    for each row execute function set_updated_at();
select crm_enable_org_rls('saved_views');
select crm_track_history('saved_views', 'saved_view', array['position']);

-- Per-user stars on records and views, shown under Favoriter in the sidebar.
create table favorites (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references organizations (id) on delete restrict,
    user_id uuid not null,
    target_type text not null
        constraint favorites_target_type_check
        check (target_type in ('company', 'person', 'deal', 'saved_view')),
    target_id uuid not null,
    -- Fractional-index key (crm.kunder.fractional).
    position text not null collate "C",
    created_at timestamptz not null default now(),
    created_by_user_id uuid references users (id),
    updated_at timestamptz not null default now(),
    updated_by_user_id uuid references users (id),
    deleted_at timestamptz,
    deleted_by_user_id uuid references users (id),
    constraint favorites_organization_id_id_key unique (organization_id, id),
    constraint favorites_user_fkey foreign key (organization_id, user_id)
        references memberships (organization_id, user_id)
);

create unique index favorites_target_key
    on favorites (organization_id, user_id, target_type, target_id)
    where deleted_at is null;
create index favorites_user_idx on favorites (organization_id, user_id, position);

create trigger favorites_set_updated_at before update on favorites
    for each row execute function set_updated_at();
select crm_enable_org_rls('favorites');
select crm_track_history('favorites', 'favorite', array['position']);
