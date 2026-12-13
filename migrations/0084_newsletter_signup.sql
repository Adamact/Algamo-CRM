-- Newsletter signups from the organization's website (#143). Runs as crm_owner.
--
-- The website's server posts a signed signup to POST /api/public/newsletter/signup/{id}.
-- The CRM stores a `pending` consent with its proof and asks the organization's ESP to
-- send the double-opt-in confirmation (the ESP sends it, never the CRM: R1); the ESP's
-- webhook (#142) confirms the consent. The request has no session, so the handler finds
-- the endpoint's organization only through `crm_newsletter_signup_endpoint_org`, a narrow
-- definer function, and continues under row-level security for that organization.
--
-- The signing secret is encrypted with the shared Fernet keyring (#108), bound to its row
-- and column, because the server computes the HMAC itself (crm.inbound.signature, the
-- same scheme as #123's forms); it is never returned after creation or rotation and never
-- in the history.

create table newsletter_signup_endpoints (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references organizations (id),
    name text not null collate "sv-SE-x-icu"
        constraint newsletter_signup_endpoints_name_length check (
            char_length(name) between 1 and 100
        ),
    secret_enc text not null,
    -- After "Skapa ny hemlighet" the old secret still verifies for 24 hours.
    previous_secret_enc text,
    previous_secret_expires_at timestamptz,
    -- The exact checkbox text; a change bumps the version. Forms still showing the
    -- previous text keep working: their consent stores that text.
    consent_text text not null
        constraint newsletter_signup_endpoints_consent_text_length check (
            char_length(consent_text) between 1 and 2000
        ),
    consent_text_version int not null default 1,
    previous_consent_text text
        constraint newsletter_signup_endpoints_previous_text_length check (
            char_length(previous_consent_text) <= 2000
        ),
    -- The ESP's confirmation template (Brevo: a template id) and the website's
    -- "Tack, kolla din inkorg" page the ESP redirects to after the click.
    doi_template_ref text not null
        constraint newsletter_signup_endpoints_template_length check (
            char_length(doi_template_ref) between 1 and 64
        ),
    redirect_url text not null
        constraint newsletter_signup_endpoints_redirect_url check (
            redirect_url like 'https://%' and char_length(redirect_url) <= 500
        ),
    is_active boolean not null default true,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    created_by_user_id uuid references users (id),
    updated_by_user_id uuid references users (id),
    deleted_at timestamptz,
    deleted_by_user_id uuid references users (id),
    constraint newsletter_signup_endpoints_organization_id_id_key unique (organization_id, id),
    constraint newsletter_signup_endpoints_previous_secret check (
        (previous_secret_enc is null) = (previous_secret_expires_at is null)
    )
);

create index newsletter_signup_endpoints_org_idx on newsletter_signup_endpoints (organization_id)
    where deleted_at is null;
create trigger newsletter_signup_endpoints_set_updated_at
    before update on newsletter_signup_endpoints
    for each row execute function set_updated_at();
select crm_enable_org_rls('newsletter_signup_endpoints');
-- Name, texts, template, redirect and "Aktiv" are in the field history; the secrets are not.
select crm_track_history(
    'newsletter_signup_endpoints',
    'newsletter_signup_endpoint',
    array['secret_enc', 'previous_secret_enc', 'previous_secret_expires_at']
);

create table newsletter_signups (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references organizations (id),
    endpoint_id uuid not null,
    -- The website's own id for the signup: the same id twice is one row.
    external_submission_id text not null
        constraint newsletter_signups_external_id_length check (
            char_length(external_submission_id) between 1 and 200
        ),
    -- crm.gdpr.email_hash of the address; null for an invalid one.
    email_hash text,
    -- The validated signup (address, names, consent proof), Fernet-encrypted and bound to
    -- the row, only until it is processed: job arguments are ids only. Wiped then.
    payload_enc text,
    consent_id uuid references marketing_consents (id) on delete set null,
    -- The contact the signup found or created; an erasure clears it.
    person_id uuid references people (id) on delete set null,
    -- The signup created the contact: the purge of unconfirmed signups may erase it.
    created_person boolean not null default false,
    status text not null default 'received'
        constraint newsletter_signups_status check (
            status in ('received', 'doi_started', 'confirmed', 'expired', 'rejected', 'failed')
        ),
    -- A short machine reason ("honeypot", "invalid_email", "esp:unavailable"), never a value.
    error text constraint newsletter_signups_error_length check (char_length(error) <= 100),
    received_at timestamptz not null default now(),
    processed_at timestamptz,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    constraint newsletter_signups_organization_id_id_key unique (organization_id, id),
    constraint newsletter_signups_endpoint_fkey foreign key (organization_id, endpoint_id)
        references newsletter_signup_endpoints (organization_id, id),
    constraint newsletter_signups_external_key unique (endpoint_id, external_submission_id)
);

create index newsletter_signups_endpoint_idx
    on newsletter_signups (organization_id, endpoint_id, received_at desc);
create index newsletter_signups_person_idx on newsletter_signups (person_id)
    where person_id is not null;
create index newsletter_signups_consent_idx on newsletter_signups (consent_id)
    where consent_id is not null;
create trigger newsletter_signups_set_updated_at before update on newsletter_signups
    for each row execute function set_updated_at();
select crm_enable_org_rls('newsletter_signups');
-- A delivery log, never deleted by the app; an erasure clears its links and hash.
create trigger crm_block_hard_delete before delete on newsletter_signups
    for each row execute function crm_block_hard_delete();
revoke delete on newsletter_signups from crm_app;

-- The organization of an active endpoint, nothing else: the only thing the public handler
-- may learn before it sets the organization context. Unknown, inactive and deleted
-- endpoints give null, so the handler answers 404 for all three alike.
create function crm_newsletter_signup_endpoint_org(p_endpoint_id uuid) returns uuid
language sql stable security definer
set search_path = pg_catalog, public
as $$
    select e.organization_id from public.newsletter_signup_endpoints e
    where e.id = p_endpoint_id and e.is_active and e.deleted_at is null
$$;
revoke all on function crm_newsletter_signup_endpoint_org(uuid) from public;
grant execute on function crm_newsletter_signup_endpoint_org(uuid) to crm_app;
create policy newsletter_signup_endpoints_definer on newsletter_signup_endpoints
    for select to crm_owner using (true);

-- The daily expiry's work list (ids only): organizations that ever had a signup endpoint.
-- Only signups make pending double opt-ins and signup-created contacts; the job then
-- works in one system transaction per organization, under row-level security.
create function crm_newsletter_signup_expiry_orgs() returns setof uuid
language sql stable security definer
set search_path = pg_catalog, public
as $$
    select distinct e.organization_id from public.newsletter_signup_endpoints e
$$;
revoke all on function crm_newsletter_signup_expiry_orgs() from public;
grant execute on function crm_newsletter_signup_expiry_orgs() to crm_app;
