-- Sponsorship packages, seasons and contributions on sponsorship deals (#49). Runs as
-- crm_owner. Only deals in a pipeline of kind 'sponsorship' may carry them; the service
-- (crm.kunder.sponsorship) enforces that, and keeps deals.amount_minor equal to the sum
-- of the live contributions while a deal has any.

create table sponsorship_packages (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references organizations (id) on delete restrict,
    name text not null collate "sv-SE-x-icu"
        constraint sponsorship_packages_name_length check (length(btrim(name)) between 1 and 100),
    description text constraint sponsorship_packages_description_length
        check (length(description) <= 2000),
    min_amount_minor bigint constraint sponsorship_packages_min_amount check (min_amount_minor >= 0),
    -- [{id, type, description, due_offset_days?}]: copied onto deals by #50 (the id keeps
    -- copies idempotent).
    default_obligations jsonb not null default '[]'
        constraint sponsorship_packages_obligations check (jsonb_typeof(default_obligations) = 'array'),
    position int not null,
    is_active boolean not null default true,
    created_at timestamptz not null default now(),
    created_by_user_id uuid references users (id),
    updated_at timestamptz not null default now(),
    updated_by_user_id uuid references users (id),
    deleted_at timestamptz,
    deleted_by_user_id uuid references users (id),
    constraint sponsorship_packages_organization_id_id_key unique (organization_id, id)
);

create unique index sponsorship_packages_name_key
    on sponsorship_packages (organization_id, lower(name)) where deleted_at is null;
create index sponsorship_packages_organization_position_idx
    on sponsorship_packages (organization_id, position);

create trigger sponsorship_packages_set_updated_at before update on sponsorship_packages
    for each row execute function set_updated_at();
select crm_enable_org_rls('sponsorship_packages');
select crm_track_history('sponsorship_packages', 'sponsorship_package', array['position']);

alter table deals
    add column sponsorship_package_id uuid,
    add column season text constraint deals_season_format check (
        season ~ '^[0-9]{4}/[0-9]{2}$'
        and ((substr(season, 1, 4)::int + 1) % 100) = substr(season, 6, 2)::int
    ),
    add constraint deals_sponsorship_package_fkey foreign key (organization_id, sponsorship_package_id)
        references sponsorship_packages (organization_id, id);

create index deals_organization_package_idx on deals (organization_id, sponsorship_package_id)
    where sponsorship_package_id is not null;

create table deal_contributions (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references organizations (id) on delete restrict,
    deal_id uuid not null,
    type text not null
        constraint deal_contributions_type check (type in ('money', 'product', 'service', 'discount')),
    description text not null
        constraint deal_contributions_description_length
            check (length(btrim(description)) between 1 and 500),
    -- In the deal's currency; a discount's value over the season.
    estimated_value_minor bigint
        constraint deal_contributions_value check (estimated_value_minor >= 0),
    status text not null default 'promised'
        constraint deal_contributions_status check (status in ('promised', 'received')),
    received_at date,
    position int not null,
    created_at timestamptz not null default now(),
    created_by_user_id uuid references users (id),
    updated_at timestamptz not null default now(),
    updated_by_user_id uuid references users (id),
    deleted_at timestamptz,
    deleted_by_user_id uuid references users (id),
    constraint deal_contributions_organization_id_id_key unique (organization_id, id),
    constraint deal_contributions_deal_fkey foreign key (organization_id, deal_id)
        references deals (organization_id, id)
);

create index deal_contributions_organization_deal_idx
    on deal_contributions (organization_id, deal_id, position);

create trigger deal_contributions_set_updated_at before update on deal_contributions
    for each row execute function set_updated_at();
select crm_enable_org_rls('deal_contributions');
select crm_track_history('deal_contributions', 'deal_contribution', array['position']);
