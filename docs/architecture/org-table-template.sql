-- Template for an organization-scoped (business) table. Copy it into your migration and
-- replace example_items with the table name; keep every part marked REQUIRED.
-- Conventions: docs/architecture/multi-tenancy.md. The tenancy tests execute this file,
-- so it must stay valid SQL.

create table example_items (
    -- REQUIRED: id, organization_id, the audit columns and soft delete.
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references organizations (id) on delete restrict,
    name text not null collate "sv-SE-x-icu",
    created_at timestamptz not null default now(),
    created_by_user_id uuid references users (id),
    -- Also the optimistic-concurrency token (expected_updated_at, #16).
    updated_at timestamptz not null default now(),
    updated_by_user_id uuid references users (id),
    -- Soft delete (#21); the app never hard-deletes business rows (R4).
    deleted_at timestamptz,
    deleted_by_user_id uuid references users (id),
    -- REQUIRED: the target of composite foreign keys from child tables,
    --   foreign key (organization_id, example_item_id)
    --       references example_items (organization_id, id)
    -- so a child row can never point at another organization's parent.
    constraint example_items_organization_id_id_key unique (organization_id, id)
);

-- REQUIRED: an index whose first column is organization_id.
create index example_items_organization_id_deleted_at_idx
    on example_items (organization_id, deleted_at);

-- Business-unique keys are partial unique indexes, so a deleted row does not block a new one.
create unique index example_items_organization_id_name_key
    on example_items (organization_id, lower(name)) where deleted_at is null;

-- REQUIRED: keeps updated_at current.
create trigger example_items_set_updated_at before update on example_items
    for each row execute function set_updated_at();

-- REQUIRED: row-level security (ENABLE + FORCE + the org_isolation policy).
select crm_enable_org_rls('example_items');

-- REQUIRED: field-level history in record_events, the hard-delete block and no DELETE for
-- crm_app. The second argument is the entity type registered in crm.entities.registry;
-- list secret-like columns in `exclude` (docs/architecture/history-and-audit.md).
select crm_track_history('example_items', 'example_item');
