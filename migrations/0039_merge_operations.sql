-- Merging companies and contacts (#62). Runs as crm_owner.
--
-- A merge re-points every relation to the surviving record and soft-deletes the other one
-- with `merged_into_id` set; history is never rewritten (R4). `merge_operations` keeps
-- what is needed to undo it: both records as they were, the field choices and every
-- relation row that moved. Rows are never deleted; GDPR erasure only scrubs snapshots.

alter table companies add column merged_into_id uuid,
    add constraint companies_merged_into_fkey foreign key (organization_id, merged_into_id)
        references companies (organization_id, id);
create index companies_organization_merged_into_idx on companies (organization_id, merged_into_id)
    where merged_into_id is not null;

alter table people add column merged_into_id uuid,
    add constraint people_merged_into_fkey foreign key (organization_id, merged_into_id)
        references people (organization_id, id);
create index people_organization_merged_into_idx on people (organization_id, merged_into_id)
    where merged_into_id is not null;

create table merge_operations (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references organizations (id) on delete restrict,
    entity_type text not null
        constraint merge_operations_entity_type check (entity_type in ('company', 'person')),
    survivor_id uuid not null,
    merged_id uuid not null,
    -- {field: "survivor" | "merged"}
    field_choices jsonb not null default '{}',
    survivor_snapshot jsonb,
    merged_snapshot jsonb,
    -- [{table, row_id, column, from_id}] and dropped junction duplicates
    -- [{table, row_id, dropped: true}]; the emails that moved carry their primary flag.
    moved_relations jsonb not null default '[]',
    performed_by_user_id uuid references users (id),
    performed_at timestamptz not null default now(),
    undone_at timestamptz,
    undone_by_user_id uuid references users (id),
    snapshots_scrubbed_at timestamptz,
    created_at timestamptz not null default now(),
    created_by_user_id uuid references users (id),
    updated_at timestamptz not null default now(),
    updated_by_user_id uuid references users (id),
    constraint merge_operations_organization_id_id_key unique (organization_id, id),
    constraint merge_operations_different check (survivor_id <> merged_id)
);

create index merge_operations_organization_survivor_idx
    on merge_operations (organization_id, survivor_id);
create index merge_operations_organization_merged_idx
    on merge_operations (organization_id, merged_id);

create trigger merge_operations_set_updated_at before update on merge_operations
    for each row execute function set_updated_at();
select crm_enable_org_rls('merge_operations');
-- The snapshots and moved rows are the undo data, not changes to show as diffs.
select crm_track_history(
    'merge_operations', 'merge_operation',
    exclude => '{survivor_snapshot,merged_snapshot,moved_relations,field_choices}'
);
