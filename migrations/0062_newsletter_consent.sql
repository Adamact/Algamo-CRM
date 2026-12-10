-- Newsletter consent records, the per-organization marketing suppression list and the
-- IP purge (#138). Runs as crm_owner. Nothing here sends anything (R1): the CRM records who
-- agreed and who said no, and later issues decide the audience from it.
-- Docs: docs/security/gdpr.md#newsletter-consent-and-the-marketing-suppression-list.

-- 1. One row per consent instance: a double opt-in (pending until confirmed) or an
-- existing customer under marknadsföringslagen 19 § andra stycket. Never edited back:
-- a new signup is a new row, a withdrawal or expiry ends the row. History-tracked; the
-- GDPR erasure deletes the subject's rows (#116).
create table marketing_consents (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references organizations (id) on delete restrict,
    -- Null for a signup from someone not (yet) in the CRM, or after the contact went.
    person_id uuid,
    -- crm.gdpr.email_hash: the same keyed hash as the suppression lists.
    email_hash text not null
        constraint marketing_consents_hash_format check (email_hash ~ '^[0-9a-f]{64}$'),
    -- Normalized like person_emails.email (crm.core.text.normalize_email); no citext.
    email text constraint marketing_consents_email_length check (length(email) <= 320),
    channel text not null default 'newsletter'
        constraint marketing_consents_channel check (channel in ('newsletter')),
    basis text not null
        constraint marketing_consents_basis check (basis in ('double_opt_in', 'existing_customer')),
    status text not null
        constraint marketing_consents_status check (
            status in ('pending', 'confirmed', 'withdrawn', 'expired')
        ),
    source text not null
        constraint marketing_consents_source check (
            source in ('website_form', 'crm_manual', 'esp_import')
        ),
    source_detail text constraint marketing_consents_source_detail_length
        check (length(source_detail) <= 500),
    -- The exact wording the person agreed to (GDPR art. 7.1: the controller can show it).
    consent_text text constraint marketing_consents_consent_text_length
        check (length(consent_text) <= 10000),
    consent_text_version text constraint marketing_consents_consent_text_version_length
        check (length(consent_text_version) <= 100),
    -- Only when the organization's store_consent_ip is on; purged 24 months after the
    -- consent ended (consent_ip_purge). Never in the field history.
    ip_address inet,
    user_agent text constraint marketing_consents_user_agent_length
        check (length(user_agent) <= 1000),
    requested_at timestamptz not null,
    confirmed_at timestamptz,
    withdrawn_at timestamptz,
    withdrawal_source text
        constraint marketing_consents_withdrawal_source check (
            withdrawal_source in (
                'esp_unsubscribe', 'esp_bounce', 'esp_complaint', 'crm_manual', 'erasure'
            )
        ),
    -- When a pending consent lapsed (the IP purge counts 24 months from here).
    expired_at timestamptz,
    -- basis = 'existing_customer': the conditions of 19 § andra stycket, attested by a member.
    customer_since date,
    opt_out_offered_at_collection boolean,
    attested_by_user_id uuid references users (id),
    created_at timestamptz not null default now(),
    created_by_user_id uuid references users (id),
    updated_at timestamptz not null default now(),
    updated_by_user_id uuid references users (id),
    constraint marketing_consents_organization_id_id_key unique (organization_id, id),
    constraint marketing_consents_person_fkey foreign key (organization_id, person_id)
        references people (organization_id, id) on delete set null (person_id),
    constraint marketing_consents_existing_customer check (
        basis <> 'existing_customer' or (
            customer_since is not null
            and opt_out_offered_at_collection is true
            and attested_by_user_id is not null
        )
    ),
    constraint marketing_consents_confirmed check (status <> 'confirmed' or confirmed_at is not null),
    constraint marketing_consents_withdrawn check (
        (status = 'withdrawn') = (withdrawn_at is not null and withdrawal_source is not null)
    ),
    constraint marketing_consents_expired check ((status = 'expired') = (expired_at is not null))
);

-- At most one live consent (pending or confirmed) per address and channel.
create unique index marketing_consents_active_key
    on marketing_consents (organization_id, email_hash, channel)
    where status in ('pending', 'confirmed');
create index marketing_consents_person_idx on marketing_consents (organization_id, person_id)
    where person_id is not null;
create index marketing_consents_hash_idx on marketing_consents (organization_id, email_hash);
create index marketing_consents_ip_purge_idx
    on marketing_consents (organization_id, coalesce(withdrawn_at, expired_at))
    where ip_address is not null or user_agent is not null;

create trigger marketing_consents_set_updated_at before update on marketing_consents
    for each row execute function set_updated_at();
select crm_enable_org_rls('marketing_consents');
-- History of every consent field; never the IP address or user agent (the purge must not
-- leave them behind in record_events) and never the hash.
select crm_track_history(
    'marketing_consents', 'marketing_consent', array['ip_address', 'user_agent', 'email_hash']
);

-- A permanent erasure of the contact (#116) removes their consent rows.
insert into gdpr_erasable_tables (table_name) values ('marketing_consents');

-- 2. The marketing suppression list: append-only, keyed hashes only (no address, no person),
-- survives every erasure. A row is lifted, never deleted, and only when the same address
-- completes a new double opt-in.
create table marketing_suppressions (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references organizations (id) on delete restrict,
    email_hash text not null
        constraint marketing_suppressions_hash_format check (email_hash ~ '^[0-9a-f]{64}$'),
    reason text not null
        constraint marketing_suppressions_reason check (
            reason in (
                'unsubscribed', 'hard_bounce', 'complaint', 'manual_opt_out', 'erased',
                'admin_block'
            )
        ),
    -- Where it came from: an ESP event, an endpoint, the erasure.
    source text not null constraint marketing_suppressions_source_length
        check (length(source) between 1 and 200),
    note text constraint marketing_suppressions_note_length check (length(note) <= 2000),
    created_at timestamptz not null default now(),
    -- Null: the system actor (Nyhetsbrevssynk, the erasure).
    created_by_user_id uuid references users (id),
    lifted_at timestamptz,
    -- The consent whose confirmation lifted it. No foreign key on purpose: an erasure that
    -- deletes that consent must leave this row exactly as it is.
    lifted_by_consent_id uuid,
    constraint marketing_suppressions_organization_id_id_key unique (organization_id, id),
    constraint marketing_suppressions_lifted check (
        (lifted_at is null) = (lifted_by_consent_id is null)
    )
);
create index marketing_suppressions_hash_idx
    on marketing_suppressions (organization_id, email_hash)
    where lifted_at is null;
create index marketing_suppressions_list_idx
    on marketing_suppressions (organization_id, created_at desc, id);

select crm_enable_org_rls('marketing_suppressions');
-- No DELETE, no TRUNCATE and only the two "lifted" columns may change.
create trigger crm_block_hard_delete before delete on marketing_suppressions
    for each row execute function crm_block_hard_delete();
revoke update, delete, truncate on marketing_suppressions from crm_app;
grant update (lifted_at, lifted_by_consent_id) on marketing_suppressions to crm_app;

-- 3. Erasure reason for #143: an unconfirmed signup purged for data minimisation. The
-- person never confirmed and never objected, so it adds no suppression.
alter table gdpr_erasure_log drop constraint gdpr_erasure_log_reason;
alter table gdpr_erasure_log add constraint gdpr_erasure_log_reason check (
    reason in ('subject_request', 'objection', 'retention', 'other', 'unconfirmed_signup_purge')
);

-- 4. The daily IP purge runs per organization (one transaction each, app.org_id set).
-- Without an organization the app role sees none, so this definer function lists them:
-- ids only (crm_owner may read every organization: organizations_select_by_owner, 0004).
create function crm_consent_ip_purge_orgs() returns setof uuid
language sql stable security definer
set search_path = pg_catalog, public
as $$
    select o.id from public.organizations o order by o.id
$$;
revoke all on function crm_consent_ip_purge_orgs() from public;
grant execute on function crm_consent_ip_purge_orgs() to crm_app;
