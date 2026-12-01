-- Admin consent requests (#71): which Microsoft 365 tenants an organization has asked an
-- IT administrator to approve the app for, and whether Microsoft has reported the
-- approval. Written only for flows started inside an organization; the public helper page
-- stores nothing. Runs as crm_owner. Docs: docs/email/admin-consent.md.

create table mail_tenant_consents (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references organizations (id) on delete restrict,
    provider text not null
        constraint mail_tenant_consents_provider check (provider in ('microsoft')),
    -- Entra tenant id (tid). Unknown until the user's account or the callback names it.
    provider_tenant_id text,
    -- The domain the member typed (student.universitet.example), lower-cased.
    tenant_domain text
        constraint mail_tenant_consents_domain_lower check (tenant_domain = lower(tenant_domain)),
    status text not null default 'requested'
        constraint mail_tenant_consents_status check (
            status in ('requested', 'granted', 'denied')
        ),
    requested_by_user_id uuid not null references users (id),
    granted_at timestamptz,
    created_at timestamptz not null default now(),
    created_by_user_id uuid references users (id),
    updated_at timestamptz not null default now(),
    updated_by_user_id uuid references users (id),
    deleted_at timestamptz,
    deleted_by_user_id uuid references users (id),
    constraint mail_tenant_consents_organization_id_id_key unique (organization_id, id),
    constraint mail_tenant_consents_tenant_known check (
        provider_tenant_id is not null or tenant_domain is not null
    )
);

-- One row per organization and tenant; until the tenant id is known, one per domain.
create unique index mail_tenant_consents_tenant_key
    on mail_tenant_consents (organization_id, provider, provider_tenant_id)
    where deleted_at is null;
create unique index mail_tenant_consents_domain_key
    on mail_tenant_consents (organization_id, provider, tenant_domain)
    where provider_tenant_id is null and deleted_at is null;
create index mail_tenant_consents_organization_idx
    on mail_tenant_consents (organization_id, deleted_at);

create trigger mail_tenant_consents_set_updated_at before update on mail_tenant_consents
    for each row execute function set_updated_at();
select crm_enable_org_rls('mail_tenant_consents');
-- Field history (status), hard-delete block, no DELETE for crm_app.
select crm_track_history('mail_tenant_consents', 'mail_tenant_consent');
