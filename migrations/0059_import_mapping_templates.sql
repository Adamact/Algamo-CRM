-- Saved column mappings for recurring imports (#66). Runs as crm_owner.
--
-- A template is the import wizard's column mapping (#57) under a name ("Mässlista"),
-- keyed by header so it applies to a file whose columns moved: per header its target,
-- the select-value and owner choices. Custom fields and options are referenced by key
-- and value, never by label. `header_fingerprint` is the SHA-256 of the sorted, folded
-- headers (crm.imports.mapping_templates.fingerprint, the same fold as the browser's
-- fold.ts): an exact match is suggested first. Ordinary org data: row-level security,
-- field history (R4), soft delete and restore (#21).
--
-- 0055 is also taken on the import commit branch (#60, history source_ref); whichever
-- merges second renumbers.

create table import_mapping_templates (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references organizations (id) on delete restrict,
    name text not null collate "sv-SE-x-icu"
        constraint import_mapping_templates_name_length
            check (length(btrim(name)) between 1 and 100),
    shape text not null
        constraint import_mapping_templates_shape check (
            shape in ('companies', 'contacts', 'contacts_with_company',
                      'deals_with_company_contact')
        ),
    header_fingerprint text not null
        constraint import_mapping_templates_fingerprint
            check (header_fingerprint ~ '^[0-9a-f]{64}$'),
    headers text[] not null
        constraint import_mapping_templates_headers check (cardinality(headers) between 1 and 500),
    mapping jsonb not null
        constraint import_mapping_templates_mapping check (
            jsonb_typeof(mapping) = 'object' and pg_column_size(mapping) <= 262144
        ),
    created_at timestamptz not null default now(),
    created_by_user_id uuid references users (id),
    updated_at timestamptz not null default now(),
    updated_by_user_id uuid references users (id),
    deleted_at timestamptz,
    deleted_by_user_id uuid references users (id),
    constraint import_mapping_templates_organization_id_id_key unique (organization_id, id)
);

-- One live template per name; a deleted one keeps its name until restored.
create unique index import_mapping_templates_name_key
    on import_mapping_templates (organization_id, lower(name))
    where deleted_at is null;
create index import_mapping_templates_fingerprint_idx
    on import_mapping_templates (organization_id, header_fingerprint)
    where deleted_at is null;

create trigger import_mapping_templates_set_updated_at before update on import_mapping_templates
    for each row execute function set_updated_at();
select crm_enable_org_rls('import_mapping_templates');
-- The mapping and headers stay out of field history: large, and select values and owner
-- names come from the user's file. The name, shape, create, rename, delete and restore
-- are tracked.
select crm_track_history(
    'import_mapping_templates', 'import_mapping',
    exclude => '{mapping,headers,header_fingerprint}'
);
