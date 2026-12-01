-- Import staging (#54): batches, their sources (file › sheet) and the staged rows. Runs as
-- crm_owner. Conventions: src/crm/imports/__init__.py.
--
-- Staged rows are transient working data with personal data in them: org-scoped with
-- forced RLS (R3), never history-tracked (the business records a commit creates get full
-- field history, #60) and purged on a schedule by the `import_retention` job. File bytes
-- are never stored: only the file name, size, SHA-256 and the mapped, normalized values.
-- Status columns are text with a CHECK (simpler to extend than an enum).

create table import_batches (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references organizations (id) on delete restrict,
    created_by_user_id uuid not null references users (id),
    name text not null constraint import_batches_name_length
        check (length(btrim(name)) between 1 and 200),
    status text not null default 'draft' constraint import_batches_status check (status in (
        'draft', 'planned', 'committing', 'committed', 'partially_committed', 'failed',
        'undoing', 'undone', 'cancelled', 'expired'
    )),
    options jsonb not null default '{}',
    counts jsonb not null default '{}',
    progress jsonb not null default '{}',
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    last_activity_at timestamptz not null default now(),
    planned_at timestamptz,
    committed_at timestamptz,
    undone_at timestamptz,
    undo_expires_at timestamptz,
    data_purged_at timestamptz,
    undone_by_user_id uuid references users (id),
    constraint import_batches_organization_id_id_key unique (organization_id, id)
);

create index import_batches_organization_created_idx
    on import_batches (organization_id, created_at desc, id desc);
create index import_batches_organization_status_idx
    on import_batches (organization_id, status, last_activity_at);

create trigger import_batches_set_updated_at before update on import_batches
    for each row execute function set_updated_at();
-- A batch is the durable record of an import: never hard-deleted, only its rows are.
create trigger crm_block_hard_delete before delete on import_batches
    for each row execute function crm_block_hard_delete();
select crm_enable_org_rls('import_batches');

create table import_sources (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references organizations (id) on delete restrict,
    batch_id uuid not null,
    position int not null,
    file_name text not null constraint import_sources_file_name_length
        check (length(file_name) between 1 and 255),
    sheet_name text constraint import_sources_sheet_name_length check (length(sheet_name) <= 255),
    file_size_bytes int not null constraint import_sources_file_size check (file_size_bytes >= 0),
    file_sha256 text not null constraint import_sources_sha256 check (file_sha256 ~ '^[0-9a-f]{64}$'),
    row_count int constraint import_sources_row_count check (row_count >= 0),
    header_row_index int not null default 0
        constraint import_sources_header_row check (header_row_index >= 0),
    encoding text constraint import_sources_encoding_length check (length(encoding) <= 40),
    delimiter text constraint import_sources_delimiter_length check (length(delimiter) <= 4),
    shape text not null constraint import_sources_shape check (shape in (
        'companies', 'contacts', 'contacts_with_company', 'deals_with_company_contact'
    )),
    column_mapping jsonb not null default '{}',
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    constraint import_sources_organization_id_id_key unique (organization_id, id),
    constraint import_sources_organization_batch_id_key unique (organization_id, batch_id, id),
    constraint import_sources_batch_fkey foreign key (organization_id, batch_id)
        references import_batches (organization_id, id)
);

-- "Den här filen och bladet finns redan i importen." (a CSV has no sheet: '' stands in).
create unique index import_sources_file_sheet_key
    on import_sources (organization_id, batch_id, file_sha256, coalesce(sheet_name, ''));
create index import_sources_organization_batch_idx
    on import_sources (organization_id, batch_id, position);

create trigger import_sources_set_updated_at before update on import_sources
    for each row execute function set_updated_at();
select crm_enable_org_rls('import_sources');
-- Removing a source (draft only) removes it and its rows.
grant delete on import_sources to crm_app;

create table import_rows (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references organizations (id) on delete restrict,
    batch_id uuid not null,
    source_id uuid not null,
    source_row_number int not null constraint import_rows_source_row_number
        check (source_row_number >= 1),
    entity_type text not null
        constraint import_rows_entity_type check (entity_type in ('company', 'contact', 'deal')),
    -- Ties the company, contact and deal parts of one source row together.
    group_key text not null,
    values jsonb not null,
    issues jsonb not null default '[]',
    status text not null constraint import_rows_status check (status in (
        'pending', 'valid', 'warning', 'error', 'excluded', 'committed', 'skipped', 'failed'
    )),
    planned_action text constraint import_rows_planned_action check (planned_action in (
        'create', 'update', 'restore_and_update', 'link_existing', 'skip'
    )),
    action_overridden boolean not null default false,
    match_record_id uuid,
    match_reason text,
    result_record_id uuid,
    previous_values jsonb,
    applied_values jsonb,
    error_code text,
    committed_at timestamptz,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    constraint import_rows_organization_id_id_key unique (organization_id, id),
    constraint import_rows_batch_fkey foreign key (organization_id, batch_id)
        references import_batches (organization_id, id),
    constraint import_rows_source_fkey foreign key (organization_id, batch_id, source_id)
        references import_sources (organization_id, batch_id, id)
);

create index import_rows_organization_batch_status_idx
    on import_rows (organization_id, batch_id, status);
create index import_rows_organization_source_row_idx
    on import_rows (organization_id, batch_id, source_id, source_row_number);
create index import_rows_organization_result_idx on import_rows (organization_id, result_record_id);
create index import_rows_organization_match_idx on import_rows (organization_id, match_record_id);

create trigger import_rows_set_updated_at before update on import_rows
    for each row execute function set_updated_at();
select crm_enable_org_rls('import_rows');
-- Re-staging a source, removing a source and cancelling delete rows (never batches).
grant delete on import_rows to crm_app;

-- The retention job (crm.imports.retention) asks which organizations have batches to
-- expire or purge: organization ids only, nothing else crosses organizations. It then
-- works in one system_tx per organization.
create policy import_batches_definer_read on import_batches for select to crm_owner
    using (true);

create function crm_import_retention_orgs(p_now timestamptz, p_draft_days int)
returns setof uuid
language sql stable security definer
set search_path = pg_catalog, public
as $$
    select distinct b.organization_id
    from public.import_batches b
    where (b.status in ('draft', 'planned')
           and b.last_activity_at < p_now - make_interval(days => p_draft_days))
       or (b.status in ('committed', 'partially_committed', 'undone')
           and b.data_purged_at is null
           and b.undo_expires_at is not null and b.undo_expires_at < p_now)
$$;

revoke execute on function crm_import_retention_orgs(timestamptz, int) from public;
grant execute on function crm_import_retention_orgs(timestamptz, int) to crm_app;
