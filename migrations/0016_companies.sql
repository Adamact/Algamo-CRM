-- Companies (Företag) and their tags (#34). Runs as crm_owner.
-- Conventions: docs/architecture/kunder.md.

-- f_unaccent (0015) is used in queries and index expressions the app role evaluates; new
-- functions get no PUBLIC execute (0001), so grant it here.
grant execute on function f_unaccent(text) to crm_app;

create table companies (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references organizations (id) on delete restrict,
    name text not null collate "sv-SE-x-icu"
        constraint companies_name_length check (length(btrim(name)) between 1 and 200),
    -- Normalized by crm.domain.org_number: 10 digits, no dash.
    org_number varchar(10) constraint companies_org_number_digits check (org_number ~ '^[0-9]{10}$'),
    -- Lowercase host without scheme, www. or path; IDN stored as Unicode.
    domain text,
    website_url text,
    -- Option values from field_options (object_type 'company').
    industry text,
    status text not null,
    lead_source text,
    lead_source_detail text,
    -- E.164.
    phone text,
    address_line1 text,
    address_line2 text,
    postal_code varchar(10),
    city text collate "sv-SE-x-icu",
    country char(2) not null default 'SE' constraint companies_country check (country ~ '^[A-Z]{2}$'),
    linkedin_url text,
    description text,
    created_at timestamptz not null default now(),
    created_by_user_id uuid references users (id),
    updated_at timestamptz not null default now(),
    updated_by_user_id uuid references users (id),
    deleted_at timestamptz,
    deleted_by_user_id uuid references users (id),
    constraint companies_organization_id_id_key unique (organization_id, id)
);

select crm_add_owner_column('companies');

-- One active company per organisationsnummer; a deleted one does not block a new one.
create unique index companies_organization_org_number_key
    on companies (organization_id, org_number)
    where org_number is not null and deleted_at is null;
create index companies_organization_domain_idx on companies (organization_id, lower(domain));
create index companies_organization_name_idx on companies (organization_id, lower(name));
create index companies_organization_id_deleted_at_idx on companies (organization_id, deleted_at);
-- Accent-insensitive search on the name ("malmo" finds "Malmö Bygg AB").
create index companies_name_search_idx
    on companies using gin (f_unaccent(lower(name)) gin_trgm_ops);

create trigger companies_set_updated_at before update on companies
    for each row execute function set_updated_at();
select crm_enable_org_rls('companies');
select crm_track_history('companies', 'company');

-- Tag links: removing a tag soft-deletes the row, adding it again restores it.
create table company_tags (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references organizations (id) on delete restrict,
    company_id uuid not null,
    tag_id uuid not null,
    created_at timestamptz not null default now(),
    created_by_user_id uuid references users (id),
    updated_at timestamptz not null default now(),
    updated_by_user_id uuid references users (id),
    deleted_at timestamptz,
    deleted_by_user_id uuid references users (id),
    constraint company_tags_organization_id_id_key unique (organization_id, id),
    constraint company_tags_company_fkey foreign key (organization_id, company_id)
        references companies (organization_id, id),
    constraint company_tags_tag_fkey foreign key (organization_id, tag_id)
        references tags (organization_id, id)
);

create unique index company_tags_pair_key on company_tags (organization_id, company_id, tag_id)
    where deleted_at is null;
create index company_tags_organization_tag_idx on company_tags (organization_id, tag_id);

create trigger company_tags_set_updated_at before update on company_tags
    for each row execute function set_updated_at();
select crm_enable_org_rls('company_tags');
select crm_track_history('company_tags', 'company_tag');
