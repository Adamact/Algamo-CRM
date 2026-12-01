-- Shared Kunder building blocks (#35): accent-insensitive search, per-org select options
-- and tags. Runs as crm_owner. Conventions: docs/architecture/kunder.md.

-- pg_trgm and unaccent are created in the baseline. f_unaccent is the IMMUTABLE wrapper
-- that index expressions need (unaccent() itself is only STABLE):
--   create index companies_name_trgm on companies
--       using gin (f_unaccent(lower(name)) gin_trgm_ops);
create function f_unaccent(text) returns text
language sql immutable parallel safe strict
set search_path = pg_catalog, public
as $$ select public.unaccent('public.unaccent'::regdictionary, $1) $$;

-- Per-org select options (Fas, Källa, Status …). `value` is stable snake_case and never
-- changes; `label` is org data in the org's default locale and may be renamed (#46).
create table field_options (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references organizations (id) on delete restrict,
    object_type text not null
        constraint field_options_object_type check (object_type in ('company', 'person', 'deal')),
    field_key text not null constraint field_options_field_key check (field_key ~ '^[a-z][a-z0-9_]*$'),
    value text not null constraint field_options_value check (value ~ '^[a-z0-9][a-z0-9_]*$'),
    label text not null collate "sv-SE-x-icu",
    color text,
    position int not null,
    is_default boolean not null default false,
    -- System options cannot be deactivated (e.g. the won/lost stages).
    is_system boolean not null default false,
    is_active boolean not null default true,
    created_at timestamptz not null default now(),
    created_by_user_id uuid references users (id),
    updated_at timestamptz not null default now(),
    updated_by_user_id uuid references users (id),
    deleted_at timestamptz,
    deleted_by_user_id uuid references users (id),
    constraint field_options_organization_id_id_key unique (organization_id, id),
    constraint field_options_system_active check (is_active or not is_system)
);

create unique index field_options_organization_value_key
    on field_options (organization_id, object_type, field_key, value) where deleted_at is null;
create index field_options_organization_field_idx
    on field_options (organization_id, object_type, field_key, position);

create trigger field_options_set_updated_at before update on field_options
    for each row execute function set_updated_at();
select crm_enable_org_rls('field_options');
select crm_track_history('field_options', 'field_option', array['position']);

-- Tags, shared by companies and contacts. Linked through junction tables whose rows are
-- soft-deleted when a tag is removed and restored when it is added again.
create table tags (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references organizations (id) on delete restrict,
    name text not null collate "sv-SE-x-icu"
        constraint tags_name_not_blank check (length(btrim(name)) between 1 and 60),
    color text,
    created_at timestamptz not null default now(),
    created_by_user_id uuid references users (id),
    updated_at timestamptz not null default now(),
    updated_by_user_id uuid references users (id),
    deleted_at timestamptz,
    deleted_by_user_id uuid references users (id),
    constraint tags_organization_id_id_key unique (organization_id, id)
);

create unique index tags_organization_name_key
    on tags (organization_id, lower(name)) where deleted_at is null;
create index tags_organization_id_deleted_at_idx on tags (organization_id, deleted_at);

create trigger tags_set_updated_at before update on tags
    for each row execute function set_updated_at();
select crm_enable_org_rls('tags');
select crm_track_history('tags', 'tag');
