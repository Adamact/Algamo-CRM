-- Notes on companies, contacts and deals (#40). Runs as crm_owner.
-- A note can concern several records, so it links through note_links.

create table notes (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references organizations (id) on delete restrict,
    title text constraint notes_title_length check (length(title) <= 200),
    -- ProseMirror JSON, sanitized on the server against an allowlist (crm.kunder.prosemirror).
    body jsonb not null,
    -- Plain text extracted on the server; this is what the history shows (old -> new).
    body_text text not null,
    created_at timestamptz not null default now(),
    created_by_user_id uuid references users (id),
    updated_at timestamptz not null default now(),
    updated_by_user_id uuid references users (id),
    deleted_at timestamptz,
    deleted_by_user_id uuid references users (id),
    constraint notes_organization_id_id_key unique (organization_id, id)
);

create index notes_organization_id_deleted_at_idx on notes (organization_id, deleted_at);

create trigger notes_set_updated_at before update on notes
    for each row execute function set_updated_at();
select crm_enable_org_rls('notes');
-- The JSON body is excluded: formatting-only changes (same text) are not history.
select crm_track_history('notes', 'note', array['body']);

create table note_links (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references organizations (id) on delete restrict,
    note_id uuid not null,
    company_id uuid,
    person_id uuid,
    deal_id uuid,
    created_at timestamptz not null default now(),
    created_by_user_id uuid references users (id),
    updated_at timestamptz not null default now(),
    updated_by_user_id uuid references users (id),
    deleted_at timestamptz,
    deleted_by_user_id uuid references users (id),
    constraint note_links_organization_id_id_key unique (organization_id, id),
    constraint note_links_one_target check (num_nonnulls(company_id, person_id, deal_id) = 1),
    constraint note_links_note_fkey foreign key (organization_id, note_id)
        references notes (organization_id, id),
    constraint note_links_company_fkey foreign key (organization_id, company_id)
        references companies (organization_id, id),
    constraint note_links_person_fkey foreign key (organization_id, person_id)
        references people (organization_id, id),
    constraint note_links_deal_fkey foreign key (organization_id, deal_id)
        references deals (organization_id, id)
);

create unique index note_links_company_key on note_links (organization_id, note_id, company_id)
    where company_id is not null and deleted_at is null;
create unique index note_links_person_key on note_links (organization_id, note_id, person_id)
    where person_id is not null and deleted_at is null;
create unique index note_links_deal_key on note_links (organization_id, note_id, deal_id)
    where deal_id is not null and deleted_at is null;
create index note_links_organization_company_idx on note_links (organization_id, company_id);
create index note_links_organization_person_idx on note_links (organization_id, person_id);
create index note_links_organization_deal_idx on note_links (organization_id, deal_id);

create trigger note_links_set_updated_at before update on note_links
    for each row execute function set_updated_at();
select crm_enable_org_rls('note_links');
select crm_track_history('note_links', 'note_link');
