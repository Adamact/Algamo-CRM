-- Per-organization pipelines, stages and deals (Affärer, #37). Runs as crm_owner.
-- Conventions: docs/architecture/kunder.md. An offert is only the stage "Offert skickad";
-- there is no offert table (R7).

create table pipelines (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references organizations (id) on delete restrict,
    name text not null collate "sv-SE-x-icu"
        constraint pipelines_name_length check (length(btrim(name)) between 1 and 100),
    -- Immutable after creation: sponsorship data (#49) depends on it.
    kind text not null constraint pipelines_kind check (kind in ('sales', 'sponsorship')),
    is_default boolean not null default false,
    currency char(3) not null constraint pipelines_currency check (currency ~ '^[A-Z]{3}$'),
    position int not null,
    created_at timestamptz not null default now(),
    created_by_user_id uuid references users (id),
    updated_at timestamptz not null default now(),
    updated_by_user_id uuid references users (id),
    deleted_at timestamptz,
    deleted_by_user_id uuid references users (id),
    constraint pipelines_organization_id_id_key unique (organization_id, id)
);

create unique index pipelines_one_default_key on pipelines (organization_id)
    where is_default and deleted_at is null;
create index pipelines_organization_position_idx on pipelines (organization_id, position);

create trigger pipelines_set_updated_at before update on pipelines
    for each row execute function set_updated_at();
select crm_enable_org_rls('pipelines');
select crm_track_history('pipelines', 'pipeline', array['position']);

create table pipeline_stages (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references organizations (id) on delete restrict,
    pipeline_id uuid not null,
    -- snake_case, immutable; the same in every language.
    key text not null constraint pipeline_stages_key check (key ~ '^[a-z][a-z0-9_]*$'),
    name text not null collate "sv-SE-x-icu"
        constraint pipeline_stages_name_length check (length(btrim(name)) between 1 and 100),
    category text not null
        constraint pipeline_stages_category check (category in ('open', 'won', 'lost')),
    probability smallint constraint pipeline_stages_probability check (probability between 0 and 100),
    color text,
    position int not null,
    created_at timestamptz not null default now(),
    created_by_user_id uuid references users (id),
    updated_at timestamptz not null default now(),
    updated_by_user_id uuid references users (id),
    deleted_at timestamptz,
    deleted_by_user_id uuid references users (id),
    constraint pipeline_stages_organization_id_id_key unique (organization_id, id),
    -- The target of the deals FK: a deal can never point at another pipeline's stage.
    constraint pipeline_stages_organization_pipeline_id_key unique (organization_id, pipeline_id, id),
    constraint pipeline_stages_pipeline_fkey foreign key (organization_id, pipeline_id)
        references pipelines (organization_id, id)
);

create unique index pipeline_stages_pipeline_key_key on pipeline_stages (pipeline_id, key)
    where deleted_at is null;
create index pipeline_stages_organization_pipeline_idx
    on pipeline_stages (organization_id, pipeline_id, position);

create trigger pipeline_stages_set_updated_at before update on pipeline_stages
    for each row execute function set_updated_at();
select crm_enable_org_rls('pipeline_stages');
select crm_track_history('pipeline_stages', 'pipeline_stage', array['position']);

create table deals (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references organizations (id) on delete restrict,
    name text not null collate "sv-SE-x-icu"
        constraint deals_name_length check (length(btrim(name)) between 1 and 200),
    pipeline_id uuid not null,
    stage_id uuid not null,
    -- Öre (minor units), never floats.
    amount_minor bigint constraint deals_amount_not_negative check (amount_minor >= 0),
    currency char(3) not null constraint deals_currency check (currency ~ '^[A-Z]{3}$'),
    amount_interval text not null default 'one_time'
        constraint deals_amount_interval check (amount_interval in ('one_time', 'monthly', 'yearly')),
    expected_close_date date,
    -- An override; the effective value is coalesce(deal.probability, stage.probability).
    probability smallint constraint deals_probability check (probability between 0 and 100),
    company_id uuid,
    primary_contact_id uuid,
    stage_changed_at timestamptz not null default now(),
    closed_at timestamptz,
    lost_reason text,
    description text,
    -- Fractional-index key for the kanban order (#45); byte order, excluded from history.
    position text collate "C" not null,
    created_at timestamptz not null default now(),
    created_by_user_id uuid references users (id),
    updated_at timestamptz not null default now(),
    updated_by_user_id uuid references users (id),
    deleted_at timestamptz,
    deleted_by_user_id uuid references users (id),
    constraint deals_organization_id_id_key unique (organization_id, id),
    constraint deals_pipeline_fkey foreign key (organization_id, pipeline_id)
        references pipelines (organization_id, id),
    constraint deals_stage_fkey foreign key (organization_id, pipeline_id, stage_id)
        references pipeline_stages (organization_id, pipeline_id, id),
    constraint deals_company_fkey foreign key (organization_id, company_id)
        references companies (organization_id, id),
    constraint deals_primary_contact_fkey foreign key (organization_id, primary_contact_id)
        references people (organization_id, id)
);

select crm_add_owner_column('deals');

create index deals_organization_stage_idx on deals (organization_id, pipeline_id, stage_id, position)
    where deleted_at is null;
create index deals_organization_company_idx on deals (organization_id, company_id);
create index deals_organization_contact_idx on deals (organization_id, primary_contact_id);
create index deals_organization_id_deleted_at_idx on deals (organization_id, deleted_at);

create trigger deals_set_updated_at before update on deals
    for each row execute function set_updated_at();
select crm_enable_org_rls('deals');
select crm_track_history('deals', 'deal', array['position']);
