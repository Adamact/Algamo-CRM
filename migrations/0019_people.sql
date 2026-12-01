-- Contact persons (Kontaktpersoner), their e-mail addresses and tags (#36). Runs as crm_owner.
-- Conventions: docs/architecture/kunder.md. Nothing here sends e-mail (R1).

create table people (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references organizations (id) on delete restrict,
    first_name text collate "sv-SE-x-icu",
    last_name text collate "sv-SE-x-icu",
    job_title text,
    company_id uuid,
    linkedin_url text,
    -- E.164.
    phone text,
    mobile_phone text,
    -- Option value from field_options (object_type 'person', field_key 'outreach_status').
    outreach_status text not null,
    outreach_status_changed_at timestamptz,
    preferred_language char(2) not null default 'sv'
        constraint people_preferred_language check (preferred_language ~ '^[a-z]{2}$'),
    -- Written later by MAIL/FUP; excluded from history.
    last_contacted_at timestamptz,
    last_reply_at timestamptz,
    description text,
    created_at timestamptz not null default now(),
    created_by_user_id uuid references users (id),
    updated_at timestamptz not null default now(),
    updated_by_user_id uuid references users (id),
    deleted_at timestamptz,
    deleted_by_user_id uuid references users (id),
    constraint people_organization_id_id_key unique (organization_id, id),
    -- A person can never point at another organization's company.
    constraint people_company_fkey foreign key (organization_id, company_id)
        references companies (organization_id, id)
);

select crm_add_owner_column('people');

create index people_organization_company_idx on people (organization_id, company_id);
create index people_organization_id_deleted_at_idx on people (organization_id, deleted_at);
create index people_organization_name_idx
    on people (organization_id, lower(last_name), lower(first_name));
create index people_name_search_idx on people
    using gin (f_unaccent(lower(coalesce(first_name, '') || ' ' || coalesce(last_name, ''))) gin_trgm_ops);

create trigger people_set_updated_at before update on people
    for each row execute function set_updated_at();
select crm_enable_org_rls('people');
select crm_track_history('people', 'person', array['last_contacted_at', 'last_reply_at']);

-- E-mail addresses: the matching key for the mailbox sync and follow-ups.
create table person_emails (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references organizations (id) on delete restrict,
    person_id uuid not null,
    -- Trimmed and lowercased by the service (no citext in this database).
    email text not null
        constraint person_emails_email_normalized check (email = lower(btrim(email)) and email like '%_@_%'),
    is_primary boolean not null default false,
    label text constraint person_emails_label check (label in ('work', 'personal')),
    -- clock_timestamp(), not now(): addresses added in one save keep their order, so
    -- "the oldest remaining address becomes primary" is well defined.
    created_at timestamptz not null default clock_timestamp(),
    created_by_user_id uuid references users (id),
    updated_at timestamptz not null default now(),
    updated_by_user_id uuid references users (id),
    deleted_at timestamptz,
    deleted_by_user_id uuid references users (id),
    constraint person_emails_organization_id_id_key unique (organization_id, id),
    constraint person_emails_person_fkey foreign key (organization_id, person_id)
        references people (organization_id, id)
);

-- At most one primary address per person.
create unique index person_emails_one_primary_key on person_emails (person_id)
    where is_primary and deleted_at is null;
-- One owner per address in an organization; a deleted person's rows stay active, so the
-- address points at the deleted person as a restore candidate (#42).
create unique index person_emails_organization_email_key on person_emails (organization_id, email)
    where deleted_at is null;
create index person_emails_organization_person_idx on person_emails (organization_id, person_id);

create trigger person_emails_set_updated_at before update on person_emails
    for each row execute function set_updated_at();
select crm_enable_org_rls('person_emails');
select crm_track_history('person_emails', 'person_email');

-- Tags, as company_tags (#34).
create table person_tags (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references organizations (id) on delete restrict,
    person_id uuid not null,
    tag_id uuid not null,
    created_at timestamptz not null default now(),
    created_by_user_id uuid references users (id),
    updated_at timestamptz not null default now(),
    updated_by_user_id uuid references users (id),
    deleted_at timestamptz,
    deleted_by_user_id uuid references users (id),
    constraint person_tags_organization_id_id_key unique (organization_id, id),
    constraint person_tags_person_fkey foreign key (organization_id, person_id)
        references people (organization_id, id),
    constraint person_tags_tag_fkey foreign key (organization_id, tag_id)
        references tags (organization_id, id)
);

create unique index person_tags_pair_key on person_tags (organization_id, person_id, tag_id)
    where deleted_at is null;
create index person_tags_organization_tag_idx on person_tags (organization_id, tag_id);

create trigger person_tags_set_updated_at before update on person_tags
    for each row execute function set_updated_at();
select crm_enable_org_rls('person_tags');
select crm_track_history('person_tags', 'person_tag');
