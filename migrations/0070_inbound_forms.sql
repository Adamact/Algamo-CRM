-- Inkommande formulär (#123). Runs as crm_owner.
--
-- A website's backend posts a signed form submission ("Boka demo") to
-- POST /api/inbound/forms/{endpoint_id}. The request has no session, so the handler finds
-- the endpoint's organization only through `crm_inbound_endpoint_org`, a narrow definer
-- function, and then continues under row-level security for that organization. The app
-- role never bypasses RLS.
--
-- The signing secret is encrypted with the shared Fernet keyring (#108), bound to its row
-- and column, because the server must compute the HMAC itself; it is never hashed, never
-- returned after creation and never in the history.

create table inbound_endpoints (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references organizations (id),
    name text not null collate "sv-SE-x-icu"
        constraint inbound_endpoints_name_length check (char_length(name) between 1 and 100),
    secret_enc text not null,
    -- After "Skapa ny hemlighet" the old secret still verifies until it expires (24 h).
    previous_secret_enc text,
    previous_secret_expires_at timestamptz,
    target_pipeline_id uuid not null references pipelines (id),
    target_stage_id uuid not null references pipeline_stages (id),
    default_owner_user_id uuid references users (id),
    is_active boolean not null default true,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    created_by_user_id uuid references users (id),
    updated_by_user_id uuid references users (id),
    deleted_at timestamptz,
    constraint inbound_endpoints_previous_secret check (
        (previous_secret_enc is null) = (previous_secret_expires_at is null)
    )
);

create index inbound_endpoints_org_idx on inbound_endpoints (organization_id)
    where deleted_at is null;
create trigger inbound_endpoints_set_updated_at before update on inbound_endpoints
    for each row execute function set_updated_at();
select crm_enable_org_rls('inbound_endpoints');
-- Name, pipeline, stage, owner and "Aktiv" are in the field history; the secrets are not.
select crm_track_history(
    'inbound_endpoints',
    'inbound_endpoint',
    array['secret_enc', 'previous_secret_enc', 'previous_secret_expires_at']
);

create table inbound_submissions (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references organizations (id),
    endpoint_id uuid not null references inbound_endpoints (id),
    -- The website's own id for the submission: the same id twice is one row.
    external_submission_id text not null
        constraint inbound_submissions_external_id_length check (
            char_length(external_submission_id) between 1 and 200
        ),
    received_at timestamptz not null default now(),
    status text not null default 'received'
        constraint inbound_submissions_status check (
            status in ('received', 'created', 'updated', 'duplicate', 'rejected', 'failed')
        ),
    -- A short machine reason ("email_suppressed", "invalid_field:email"), never a value.
    error text constraint inbound_submissions_error_length check (char_length(error) <= 200),
    -- The validated submission; set to null after 90 days (crm.inbound.retention) and when
    -- the person is erased (#116).
    payload jsonb,
    processed_at timestamptz,
    -- What processing created or reused. People and companies can be erased (#116), so the
    -- links clear themselves.
    created_company_id uuid references companies (id) on delete set null,
    created_person_id uuid references people (id) on delete set null,
    created_deal_id uuid references deals (id) on delete set null,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    constraint inbound_submissions_external_key unique (endpoint_id, external_submission_id)
);

create index inbound_submissions_endpoint_idx
    on inbound_submissions (organization_id, endpoint_id, received_at desc);
-- The purge job's work list.
create index inbound_submissions_payload_idx on inbound_submissions (received_at)
    where payload is not null;
create index inbound_submissions_person_idx on inbound_submissions (created_person_id)
    where created_person_id is not null;
create trigger inbound_submissions_set_updated_at before update on inbound_submissions
    for each row execute function set_updated_at();
select crm_enable_org_rls('inbound_submissions');
-- A delivery log, never deleted by the app: the purge nulls the payload instead.
create trigger crm_block_hard_delete before delete on inbound_submissions
    for each row execute function crm_block_hard_delete();
revoke delete on inbound_submissions from crm_app;

-- The organization of an active endpoint, nothing else: the only thing the public handler
-- may learn before it sets the organization context. Unknown, inactive and deleted
-- endpoints give null, so the handler answers 404 for all three alike.
create function crm_inbound_endpoint_org(p_endpoint_id uuid) returns uuid
language sql stable security definer
set search_path = pg_catalog, public
as $$
    select e.organization_id from public.inbound_endpoints e
    where e.id = p_endpoint_id and e.is_active and e.deleted_at is null
$$;
revoke all on function crm_inbound_endpoint_org(uuid) from public;
grant execute on function crm_inbound_endpoint_org(uuid) to crm_app;

create policy inbound_endpoints_definer on inbound_endpoints for select to crm_owner
    using (true);

-- The daily purge's work list (ids only): organizations with a payload older than the
-- retention. The job then clears them in one system transaction per organization.
create function crm_inbound_purge_orgs(p_before timestamptz) returns setof uuid
language sql stable security definer
set search_path = pg_catalog, public
as $$
    select distinct s.organization_id from public.inbound_submissions s
    where s.payload is not null and s.received_at < p_before
$$;
revoke all on function crm_inbound_purge_orgs(timestamptz) from public;
grant execute on function crm_inbound_purge_orgs(timestamptz) to crm_app;

create policy inbound_submissions_definer on inbound_submissions for select to crm_owner
    using (true);

-- The follow-up's email template ("Svar på demoförfrågan"): the draft dialog starts from it
-- unless the user picks another one.
alter table follow_ups add column template_id uuid references email_templates (id);
