-- Newsletter sync to the organization's email-marketing service (#141). Runs as crm_owner.
--
-- An admin connects the organization's own ESP account (Brevo, #140) with a restricted
-- API key; a worker job then keeps the account's audience list and segment lists in line
-- with who may receive the newsletter (crm.newsletter.eligibility). The CRM never sends
-- the newsletter (R1): a person does, in the ESP.
--
-- The API key is encrypted with the shared Fernet keyring (#108), bound to its row and
-- column, and never in the field history; the history shows its masked hint instead.

create table esp_connections (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references organizations (id),
    provider text not null
        constraint esp_connections_provider check (provider in ('brevo')),
    api_key_enc text,
    -- The key's last four characters ("…ab12"), for the settings page and the history.
    api_key_hint text
        constraint esp_connections_api_key_hint_length check (char_length(api_key_hint) <= 8),
    audience_list_id text
        constraint esp_connections_audience_list_id_length check (
            char_length(audience_list_id) <= 64
        ),
    audience_list_name text
        constraint esp_connections_audience_list_name_length check (
            char_length(audience_list_name) <= 200
        ),
    status text not null default 'active'
        constraint esp_connections_status check (status in ('active', 'error', 'disconnected')),
    -- A short code (`auth_failed`, `rate_limited`, `unavailable`, `invalid_parameter`),
    -- never a provider message or a key.
    last_error text
        constraint esp_connections_last_error_length check (char_length(last_error) <= 100),
    last_sync_at timestamptz,
    last_attempt_at timestamptz,
    consecutive_failures int not null default 0,
    -- Set in the transaction of a withdrawal, a suppression, an erasure or "Synka nu": the
    -- minute's cron syncs the organization then, instead of within 15 minutes.
    sync_requested_at timestamptz,
    -- Counts and error codes only, never an address.
    last_sync_result jsonb,
    -- For the ESP's webhooks (#142).
    webhook_token_hash text,
    connected_by_user_id uuid references users (id),
    connected_at timestamptz,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    created_by_user_id uuid references users (id),
    updated_by_user_id uuid references users (id),
    deleted_at timestamptz,
    deleted_by_user_id uuid references users (id),
    constraint esp_connections_organization_id_id_key unique (organization_id, id),
    -- A connection has its key and list; a disconnected one never has a key.
    constraint esp_connections_key check (
        (status = 'disconnected' and api_key_enc is null)
        or (status <> 'disconnected' and api_key_enc is not null and audience_list_id is not null)
    )
);

-- One connection per organization: "Koppla från" keeps the row (its history shows who
-- connected and disconnected when), and connecting again reuses it.
create unique index esp_connections_org_key on esp_connections (organization_id)
    where deleted_at is null;
create trigger esp_connections_set_updated_at before update on esp_connections
    for each row execute function set_updated_at();
select crm_enable_org_rls('esp_connections');
select crm_track_history(
    'esp_connections',
    'esp_connection',
    array[
        'api_key_enc', 'last_error', 'last_sync_at', 'last_attempt_at', 'consecutive_failures',
        'sync_requested_at', 'last_sync_result', 'webhook_token_hash'
    ]
);

-- The sync job's work list (ids only): organizations whose connection is due. A healthy
-- connection is due every 15 minutes or when a sync was requested; after failures it
-- waits 2, 4, 8 ... minutes, at most an hour, whatever was requested.
create policy esp_connections_definer on esp_connections for select to crm_owner using (true);
create function crm_esp_sync_due_orgs() returns setof uuid
language sql stable security definer
set search_path = pg_catalog, public
as $$
    select c.organization_id from public.esp_connections c
    where c.status <> 'disconnected' and c.deleted_at is null
      and (
        c.last_attempt_at is null
        or (c.consecutive_failures = 0
            and (c.sync_requested_at is not null
                 or c.last_attempt_at <= now() - interval '15 minutes'))
        or (c.consecutive_failures > 0
            and c.last_attempt_at <= now() - least(
                interval '1 minute' * power(2, least(c.consecutive_failures, 6)),
                interval '60 minutes'))
      )
$$;
revoke all on function crm_esp_sync_due_orgs() from public;
grant execute on function crm_esp_sync_due_orgs() to crm_app;

-- Segments: a shared people view (#43) whose contacts, intersected with the audience, are
-- kept on their own ESP list. A segment can never add anyone outside the audience.
create table newsletter_segments (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references organizations (id),
    name text not null collate "sv-SE-x-icu"
        constraint newsletter_segments_name_length check (char_length(name) between 1 and 100),
    saved_view_id uuid not null,
    -- Created by the first sync after the segment is (ESP list ids are text).
    esp_list_id text
        constraint newsletter_segments_esp_list_id_length check (char_length(esp_list_id) <= 64),
    is_active boolean not null default true,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    created_by_user_id uuid references users (id),
    updated_by_user_id uuid references users (id),
    deleted_at timestamptz,
    deleted_by_user_id uuid references users (id),
    constraint newsletter_segments_organization_id_id_key unique (organization_id, id),
    constraint newsletter_segments_saved_view_fkey foreign key (organization_id, saved_view_id)
        references saved_views (organization_id, id)
);

create unique index newsletter_segments_org_name_key
    on newsletter_segments (organization_id, lower(name)) where deleted_at is null;
create trigger newsletter_segments_set_updated_at before update on newsletter_segments
    for each row execute function set_updated_at();
select crm_enable_org_rls('newsletter_segments');
select crm_track_history('newsletter_segments', 'newsletter_segment');

-- What the CRM last put in the ESP, per contact: the diff of the next sync. `email` is
-- kept because the ESP knows a contact by its address: when the contact is erased (the FK
-- sets person_id to null) the next sync deletes the ESP contact by it and then this row.
create table esp_contact_links (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references organizations (id),
    person_id uuid,
    email text not null
        constraint esp_contact_links_email_length check (char_length(email) <= 320),
    -- crm.gdpr.email_hash: matches the ESP's webhooks (#142) without reading addresses.
    email_hash text not null,
    esp_contact_id text
        constraint esp_contact_links_esp_contact_id_length check (
            char_length(esp_contact_id) <= 64
        ),
    -- The ESP lists the contact is on because of the CRM: the audience and its segments.
    list_ids text[] not null default '{}',
    last_payload_hash text,
    last_synced_at timestamptz,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    constraint esp_contact_links_organization_id_id_key unique (organization_id, id),
    constraint esp_contact_links_person_fkey foreign key (organization_id, person_id)
        references people (organization_id, id) on delete set null (person_id)
);

create unique index esp_contact_links_person_key on esp_contact_links (organization_id, person_id)
    where person_id is not null;
create index esp_contact_links_erased_idx on esp_contact_links (organization_id)
    where person_id is null;
create trigger esp_contact_links_set_updated_at before update on esp_contact_links
    for each row execute function set_updated_at();
select crm_enable_org_rls('esp_contact_links');
-- The sync deletes a link once the address is on no list or the ESP contact is deleted:
-- bookkeeping, not a record (no history, no soft delete).
grant delete on esp_contact_links to crm_app;
