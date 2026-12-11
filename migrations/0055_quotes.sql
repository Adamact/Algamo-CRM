-- Offerter (#119): quotes on deals, the organization's quote tiers and per-year quote
-- numbers. Runs as crm_owner. Until #119 an offert was only the deal stage "Offert
-- skickad" (R7); the stage stays, and crm.kunder.quotes moves a deal there when one of its
-- quotes is sent.
--
-- Tiers: sales offerings (Älgamo's Kontroll plans) live in quote_tiers. Sponsorship deals
-- already have packages (#49, sponsorship_packages); a quote on such a deal names its
-- package in sponsorship_package_id instead of duplicating the packages as tiers.

create table quote_tiers (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references organizations (id) on delete restrict,
    name text not null collate "sv-SE-x-icu"
        constraint quote_tiers_name_length check (length(btrim(name)) between 1 and 100),
    description text constraint quote_tiers_description_length check (length(description) <= 2000),
    default_amount_minor bigint
        constraint quote_tiers_default_amount check (default_amount_minor >= 0),
    currency char(3) not null default 'SEK'
        constraint quote_tiers_currency check (currency ~ '^[A-Z]{3}$'),
    billing_period text not null default 'monthly'
        constraint quote_tiers_billing_period check (billing_period in ('one_time', 'monthly', 'yearly')),
    invoice_quota_per_month integer
        constraint quote_tiers_invoice_quota check (invoice_quota_per_month >= 0),
    binding_months smallint constraint quote_tiers_binding_months check (binding_months >= 0),
    position integer not null,
    is_active boolean not null default true,
    created_at timestamptz not null default now(),
    created_by_user_id uuid references users (id),
    updated_at timestamptz not null default now(),
    updated_by_user_id uuid references users (id),
    deleted_at timestamptz,
    deleted_by_user_id uuid references users (id),
    constraint quote_tiers_organization_id_id_key unique (organization_id, id)
);

create unique index quote_tiers_name_key
    on quote_tiers (organization_id, lower(name)) where deleted_at is null;
create index quote_tiers_organization_position_idx on quote_tiers (organization_id, position);

create trigger quote_tiers_set_updated_at before update on quote_tiers
    for each row execute function set_updated_at();
select crm_enable_org_rls('quote_tiers');
select crm_track_history('quote_tiers', 'quote_tier', array['position']);

create table quotes (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references organizations (id) on delete restrict,
    deal_id uuid not null,
    -- The deal's company when the quote was made: what was offered to whom stays on record
    -- even if the deal later changes company.
    company_id uuid not null,
    contact_person_id uuid,
    -- The quote this one replaces ("Ny version", #121).
    supersedes_quote_id uuid,
    -- OFF-{YYYY}-{NNNN}, allocated from quote_number_sequences; never reused.
    quote_number text not null,
    title text not null collate "sv-SE-x-icu"
        constraint quotes_title_length check (length(btrim(title)) between 1 and 200),
    status text not null default 'draft'
        constraint quotes_status check (
            status in ('draft', 'sent', 'accepted', 'rejected', 'expired', 'withdrawn')
        ),
    tier_id uuid,
    sponsorship_package_id uuid,
    amount_minor bigint constraint quotes_amount check (amount_minor >= 0),
    currency char(3) not null default 'SEK'
        constraint quotes_currency check (currency ~ '^[A-Z]{3}$'),
    billing_period text not null default 'monthly'
        constraint quotes_billing_period check (billing_period in ('one_time', 'monthly', 'yearly')),
    -- Non-monetary value: "2 st 3D-skrivare + 20 % rabatt".
    value_description text
        constraint quotes_value_description_length check (length(value_description) <= 2000),
    invoice_volume_per_month integer
        constraint quotes_invoice_volume check (invoice_volume_per_month >= 0),
    binding_months smallint constraint quotes_binding_months check (binding_months >= 0),
    valid_until date,
    sent_at timestamptz,
    decided_at timestamptz,
    decision_reason text
        constraint quotes_decision_reason_length check (length(decision_reason) <= 2000),
    owner_user_id uuid references users (id),
    notes text constraint quotes_notes_length check (length(notes) <= 10000),
    created_at timestamptz not null default now(),
    created_by_user_id uuid references users (id),
    -- Also the optimistic-concurrency token (expected_updated_at, #16).
    updated_at timestamptz not null default now(),
    updated_by_user_id uuid references users (id),
    deleted_at timestamptz,
    deleted_by_user_id uuid references users (id),
    constraint quotes_organization_id_id_key unique (organization_id, id),
    constraint quotes_one_tier check (tier_id is null or sponsorship_package_id is null),
    constraint quotes_deal_fkey foreign key (organization_id, deal_id)
        references deals (organization_id, id),
    constraint quotes_company_fkey foreign key (organization_id, company_id)
        references companies (organization_id, id),
    constraint quotes_contact_person_fkey foreign key (organization_id, contact_person_id)
        references people (organization_id, id),
    constraint quotes_supersedes_fkey foreign key (organization_id, supersedes_quote_id)
        references quotes (organization_id, id),
    constraint quotes_tier_fkey foreign key (organization_id, tier_id)
        references quote_tiers (organization_id, id),
    constraint quotes_sponsorship_package_fkey foreign key (organization_id, sponsorship_package_id)
        references sponsorship_packages (organization_id, id)
);

create unique index quotes_number_key on quotes (organization_id, quote_number);
create index quotes_organization_deal_idx on quotes (organization_id, deal_id);
create index quotes_organization_company_idx on quotes (organization_id, company_id);
create index quotes_organization_status_valid_until_idx
    on quotes (organization_id, status, valid_until);

create trigger quotes_set_updated_at before update on quotes
    for each row execute function set_updated_at();
select crm_enable_org_rls('quotes');
select crm_track_history('quotes', 'quote');

-- The last quote number per organization and calendar year (Europe/Stockholm). Bumped
-- with INSERT ... ON CONFLICT DO UPDATE inside the creating transaction, so concurrent
-- creates queue on the row and a rolled-back create leaves no gap.
create table quote_number_sequences (
    organization_id uuid not null references organizations (id) on delete restrict,
    year smallint not null constraint quote_number_sequences_year check (year between 2000 and 9999),
    last_value integer not null constraint quote_number_sequences_last_value check (last_value >= 1),
    primary key (organization_id, year)
);

-- A counter, not a record: no history of its own (each number shows in the quote's
-- "created" event) and never deleted.
create trigger crm_block_hard_delete before delete on quote_number_sequences
    for each row execute function crm_block_hard_delete();
select crm_enable_org_rls('quote_number_sequences');
