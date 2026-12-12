-- Mål (#99): an organization's goals for a period ("Sponsring säsong 2026/27", "Vunnet Q1
-- 2027"), each shown on Översikt as a widget with what was secured against the target.
-- Runs as crm_owner. Admins edit under Inställningar → Mål; every member reads. "Arkivera"
-- is the soft delete; "Återställ" brings a goal back. Field history like every record (R4).

create table org_goals (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references organizations (id) on delete restrict,
    name text not null collate "sv-SE-x-icu"
        constraint org_goals_name_length check (length(btrim(name)) between 1 and 100),
    -- Null: every pipeline of the organization.
    pipeline_id uuid,
    period_start date not null,
    period_end date not null,
    target_amount_minor bigint not null
        constraint org_goals_target check (target_amount_minor > 0 and target_amount_minor <= 1000000000000000),
    currency char(3) not null default 'SEK' constraint org_goals_currency check (currency ~ '^[A-Z]{3}$'),
    include_in_kind boolean not null default true,
    show_on_dashboard boolean not null default true,
    created_at timestamptz not null default now(),
    created_by_user_id uuid references users (id),
    updated_at timestamptz not null default now(),
    updated_by_user_id uuid references users (id),
    deleted_at timestamptz,
    deleted_by_user_id uuid references users (id),
    constraint org_goals_period check (period_end >= period_start),
    constraint org_goals_organization_id_id_key unique (organization_id, id),
    constraint org_goals_pipeline_fkey foreign key (organization_id, pipeline_id)
        references pipelines (organization_id, id)
);

create index org_goals_organization_idx on org_goals (organization_id, period_start, id)
    where deleted_at is null;

create trigger org_goals_set_updated_at before update on org_goals
    for each row execute function set_updated_at();
select crm_enable_org_rls('org_goals');
select crm_track_history('org_goals', 'org_goal');
