-- Sponsor return obligations (Motprestationer, #50). Runs as crm_owner. Only deals in a
-- sponsorship pipeline may have them; the service (crm.kunder.obligations) enforces that.

create table sponsor_obligations (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references organizations (id) on delete restrict,
    deal_id uuid not null,
    type text not null constraint sponsor_obligations_type check (
        type in ('logo_placement', 'social_media_post', 'event', 'website_logo', 'other')
    ),
    description text not null collate "sv-SE-x-icu"
        constraint sponsor_obligations_description_length
            check (length(btrim(description)) between 1 and 500),
    due_date date,
    status text not null default 'planned' constraint sponsor_obligations_status check (
        status in ('planned', 'in_progress', 'delivered', 'cancelled')
    ),
    delivered_at date,
    evidence_url text constraint sponsor_obligations_evidence_url check (
        evidence_url ~ '^https://' and length(evidence_url) <= 2000
    ),
    notes text constraint sponsor_obligations_notes_length check (length(notes) <= 5000),
    -- The package's default obligation it was copied from (#49 default_obligations[].id).
    source_package_item_id uuid,
    created_at timestamptz not null default now(),
    created_by_user_id uuid references users (id),
    updated_at timestamptz not null default now(),
    updated_by_user_id uuid references users (id),
    deleted_at timestamptz,
    deleted_by_user_id uuid references users (id),
    constraint sponsor_obligations_organization_id_id_key unique (organization_id, id),
    constraint sponsor_obligations_deal_fkey foreign key (organization_id, deal_id)
        references deals (organization_id, id),
    constraint sponsor_obligations_delivered check ((status = 'delivered') = (delivered_at is not null))
);

-- Ansvarig: an owner column (#30), so a handover moves a leaving member's open obligations.
select crm_add_owner_column('sponsor_obligations', 'responsible_user_id');

-- "Skapa från paket" copies each package item once per deal.
create unique index sponsor_obligations_source_key
    on sponsor_obligations (deal_id, source_package_item_id)
    where source_package_item_id is not null and deleted_at is null;
create index sponsor_obligations_status_due_idx
    on sponsor_obligations (organization_id, status, due_date);
create index sponsor_obligations_organization_deal_idx
    on sponsor_obligations (organization_id, deal_id);

create trigger sponsor_obligations_set_updated_at before update on sponsor_obligations
    for each row execute function set_updated_at();
select crm_enable_org_rls('sponsor_obligations');
select crm_track_history('sponsor_obligations', 'sponsor_obligation');
