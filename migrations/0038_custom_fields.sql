-- Per-organization custom fields on companies, contacts and deals (#47). Runs as
-- crm_owner. A fixed schema plus a jsonb `custom_fields` column per record and a small
-- definitions table: an organization's own fields never become columns of the shared
-- schema (R3). The values are validated against the active definitions by
-- crm.kunder.custom_fields; select options live in field_options as `custom.<key>`.

create table custom_field_definitions (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references organizations (id) on delete restrict,
    object_type text not null
        constraint custom_field_definitions_object_type check (object_type in ('company', 'person', 'deal')),
    -- ASCII snake_case from the label at creation; never changes.
    key text not null constraint custom_field_definitions_key check (key ~ '^[a-z][a-z0-9_]{0,49}$'),
    label text not null collate "sv-SE-x-icu"
        constraint custom_field_definitions_label check (length(btrim(label)) between 1 and 100),
    help_text text constraint custom_field_definitions_help check (length(help_text) <= 500),
    -- Immutable after creation (a new field is needed for another type).
    type text not null constraint custom_field_definitions_type check (type in (
        'text', 'long_text', 'number', 'money', 'date', 'boolean', 'select', 'multi_select',
        'url', 'email', 'user'
    )),
    is_required boolean not null default false,
    -- {"field_key": <another field>, "equals": <value>}: shown only then.
    visible_when jsonb constraint custom_field_definitions_visible_when
        check (visible_when is null or jsonb_typeof(visible_when) = 'object'),
    position int not null,
    is_active boolean not null default true,
    -- Set when a field template created it (#47, e.g. `attestro` in #48).
    source_template text,
    created_at timestamptz not null default now(),
    created_by_user_id uuid references users (id),
    updated_at timestamptz not null default now(),
    updated_by_user_id uuid references users (id),
    deleted_at timestamptz,
    deleted_by_user_id uuid references users (id),
    constraint custom_field_definitions_organization_id_id_key unique (organization_id, id)
);

create unique index custom_field_definitions_key_key
    on custom_field_definitions (organization_id, object_type, key) where deleted_at is null;
create index custom_field_definitions_organization_object_idx
    on custom_field_definitions (organization_id, object_type, position);

create trigger custom_field_definitions_set_updated_at before update on custom_field_definitions
    for each row execute function set_updated_at();
select crm_enable_org_rls('custom_field_definitions');
select crm_track_history('custom_field_definitions', 'custom_field_definition', array['position']);

-- A custom select field's options are `custom.<key>` in field_options.
alter table field_options drop constraint field_options_field_key;
alter table field_options add constraint field_options_field_key
    check (field_key ~ '^(custom\.)?[a-z][a-z0-9_]*$');

alter table companies add column custom_fields jsonb not null default '{}'
    constraint companies_custom_fields_object check (jsonb_typeof(custom_fields) = 'object');
alter table people add column custom_fields jsonb not null default '{}'
    constraint people_custom_fields_object check (jsonb_typeof(custom_fields) = 'object');
alter table deals add column custom_fields jsonb not null default '{}'
    constraint deals_custom_fields_object check (jsonb_typeof(custom_fields) = 'object');

create index companies_custom_fields_idx on companies using gin (custom_fields jsonb_path_ops);
create index people_custom_fields_idx on people using gin (custom_fields jsonb_path_ops);
create index deals_custom_fields_idx on deals using gin (custom_fields jsonb_path_ops);

-- Each custom field is its own history row (`custom_fields.<key>`); the excluded columns
-- stay as they were (0016, 0019, 0020).
select crm_track_history('companies', 'company', expand_jsonb => '{custom_fields}');
select crm_track_history(
    'people', 'person', array['last_contacted_at', 'last_reply_at'],
    expand_jsonb => '{custom_fields}'
);
select crm_track_history('deals', 'deal', array['position'], expand_jsonb => '{custom_fields}');
