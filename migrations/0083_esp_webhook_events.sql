-- ESP webhooks and the nightly reconciliation (#142). Runs as crm_owner.
--
-- The organization's ESP (Brevo) posts unsubscribes, hard bounces, spam complaints and
-- list additions (a confirmed double opt-in) to POST /api/webhooks/esp/{connection_id},
-- authenticated with a per-connection bearer token stored only as a SHA-256 hash. Each
-- event is stored once (idempotency), applied by a worker job, and then holds no address
-- and no payload: only its type, the address's suppression hash and the outcome. A
-- nightly job pulls the ESP's unsubscribed and blocklisted contacts as a safety net.

alter table esp_connections
    -- The ESP's id for the registered webhook, and when the CRM last heard from it.
    add column webhook_id text
        constraint esp_connections_webhook_id_length check (char_length(webhook_id) <= 64),
    add column webhook_registered_at timestamptz,
    add column last_webhook_at timestamptz,
    add column last_reconciled_at timestamptz,
    -- When a reconciliation last applied an opt-out no webhook had delivered: with no
    -- webhook for 30 days, the settings page warns that webhooks do not seem to arrive.
    add column reconcile_missed_at timestamptz,
    add column last_reconcile_result jsonb;

-- The history already leaves out the token hash; these are bookkeeping too.
select crm_track_history(
    'esp_connections',
    'esp_connection',
    array[
        'api_key_enc', 'last_error', 'last_sync_at', 'last_attempt_at', 'consecutive_failures',
        'sync_requested_at', 'last_sync_result', 'webhook_token_hash', 'last_webhook_at',
        'last_reconciled_at', 'reconcile_missed_at', 'last_reconcile_result'
    ]
);

create table esp_webhook_events (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references organizations (id),
    connection_id uuid not null,
    -- The provider's event id, else the SHA-256 of the canonical payload; reconciliation
    -- uses "reconcile:<email hash>:<date>".
    event_key text not null
        constraint esp_webhook_events_event_key_length check (char_length(event_key) <= 200),
    event_type text not null
        constraint esp_webhook_events_event_type check (
            event_type in ('unsubscribed', 'hard_bounce', 'spam', 'soft_bounce',
                           'list_addition', 'other')
        ),
    -- crm.gdpr.email_hash of the address.
    email_hash text,
    -- The address itself, Fernet-encrypted and bound to the row (#108), only until the
    -- event is processed: job arguments are ids only, so the worker reads it here. Wiped
    -- by the processing.
    email_enc text,
    occurred_at timestamptz,
    received_at timestamptz not null default now(),
    processed_at timestamptz,
    result text
        constraint esp_webhook_events_result check (
            result in ('applied', 'duplicate', 'ignored', 'error')
        ),
    -- A short code, never a provider message or an address.
    error text
        constraint esp_webhook_events_error_length check (char_length(error) <= 100),
    constraint esp_webhook_events_organization_id_id_key unique (organization_id, id),
    constraint esp_webhook_events_connection_fkey foreign key (organization_id, connection_id)
        references esp_connections (organization_id, id),
    constraint esp_webhook_events_key unique (connection_id, event_key)
);

create index esp_webhook_events_purge
    on esp_webhook_events (organization_id, (coalesce(processed_at, received_at)));
select crm_enable_org_rls('esp_webhook_events');
-- The retention purge deletes rows 180 days after they were processed (or received, for
-- one whose job never ran): a log, not a record.
grant delete on esp_webhook_events to crm_app;

-- The public endpoint's only lookup before an organization context exists: the
-- organization and token hash of a connection that is connected and has a webhook.
-- Nothing for an unknown, disconnected or deleted connection.
create function crm_esp_webhook_connection(p_connection_id uuid)
returns table (organization_id uuid, webhook_token_hash text)
language sql stable security definer
set search_path = pg_catalog, public
as $$
    select c.organization_id, c.webhook_token_hash from public.esp_connections c
    where c.id = p_connection_id and c.status <> 'disconnected' and c.deleted_at is null
      and c.webhook_token_hash is not null
$$;
revoke all on function crm_esp_webhook_connection(uuid) from public;
grant execute on function crm_esp_webhook_connection(uuid) to crm_app;

-- The nightly job's work list (ids only): organizations with a connection to reconcile,
-- or with webhook events past the 180-day retention.
create policy esp_webhook_events_definer on esp_webhook_events for select to crm_owner
    using (true);
create function crm_esp_nightly_orgs() returns setof uuid
language sql stable security definer
set search_path = pg_catalog, public
as $$
    select c.organization_id from public.esp_connections c
    where c.status <> 'disconnected' and c.deleted_at is null
    union
    select e.organization_id from public.esp_webhook_events e
    where coalesce(e.processed_at, e.received_at) < now() - interval '180 days'
$$;
revoke all on function crm_esp_nightly_orgs() from public;
grant execute on function crm_esp_nightly_orgs() to crm_app;

-- "{namn} markerade nyhetsbrevet som skräppost och har spärrats för utskick": an in-app
-- notice to the contact's owner on a spam complaint (never an email, R1).
alter table notifications drop constraint notifications_type;
alter table notifications add constraint notifications_type check (
    type in (
        'task_assigned', 'task_due', 'reply_received', 'follow_ups_reassigned',
        'final_review_due', 'daily_summary', 'webhook_disabled', 'newsletter_complaint'
    )
);
alter table notification_preferences drop constraint notification_preferences_type;
alter table notification_preferences add constraint notification_preferences_type check (
    type in (
        'task_assigned', 'task_due', 'reply_received', 'follow_ups_reassigned',
        'final_review_due', 'daily_summary', 'webhook_disabled', 'newsletter_complaint'
    )
);
