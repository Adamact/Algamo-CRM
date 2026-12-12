-- Utgående webhooks (#137). Runs as crm_owner.
--
-- An admin subscribes an https URL to record events (company.*, person.*, deal.*,
-- deal.stage_changed, quote.*). Each event is written to `webhook_deliveries` in the same
-- transaction as the change (an outbox, crm.webhooks.outbox), so a rolled-back change
-- delivers nothing and a committed one is never lost. A worker job signs and posts them.
--
-- The signing secret is encrypted with the shared Fernet keyring (#108), bound to its row
-- and column, because the worker must compute the HMAC; it is shown once, never returned
-- again and never in the history.

create table webhook_endpoints (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references organizations (id),
    name text not null collate "sv-SE-x-icu"
        constraint webhook_endpoints_name_length check (char_length(name) between 1 and 100),
    url text not null
        constraint webhook_endpoints_url_https check (
            url ~ '^https://' and char_length(url) <= 2000
        ),
    secret_enc text not null,
    event_types text[] not null
        constraint webhook_endpoints_event_types check (cardinality(event_types) between 1 and 50),
    is_active boolean not null default true,
    consecutive_failures int not null default 0,
    -- Why the endpoint stopped: "consecutive_failures" (automatic) or "manual".
    disabled_reason text
        constraint webhook_endpoints_disabled_reason check (
            disabled_reason in ('consecutive_failures', 'manual')
        ),
    -- The admin confirmed that data leaves Älgamo CRM for a recipient the organization
    -- answers for (GDPR); required to create an endpoint.
    gdpr_confirmed_by_user_id uuid not null references users (id),
    gdpr_confirmed_at timestamptz not null,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    created_by_user_id uuid references users (id),
    updated_by_user_id uuid references users (id),
    deleted_at timestamptz,
    deleted_by_user_id uuid references users (id),
    constraint webhook_endpoints_org_id_key unique (organization_id, id)
);

create index webhook_endpoints_org_idx on webhook_endpoints (organization_id)
    where deleted_at is null;
create trigger webhook_endpoints_set_updated_at before update on webhook_endpoints
    for each row execute function set_updated_at();
select crm_enable_org_rls('webhook_endpoints');
-- Name, URL, events, "Aktiv" (with why it stopped) and the GDPR confirmation are in the
-- field history. The secret is not, and neither is the failure count, which changes with
-- every attempt (the delivery log shows those).
select crm_track_history(
    'webhook_endpoints', 'webhook_endpoint', array['secret_enc', 'consecutive_failures']
);

create table webhook_deliveries (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references organizations (id),
    endpoint_id uuid not null,
    -- One event can go to several endpoints: they share the event id (X-Algamo-Event-Id).
    event_id uuid not null,
    event_type text not null
        constraint webhook_deliveries_event_type_length check (char_length(event_type) <= 60),
    -- The record the event is about, for the delivery log and GDPR erasure (#116).
    entity_type text,
    entity_id uuid,
    -- The signed body; null after the 30-day retention or a GDPR erasure.
    payload jsonb,
    attempt int not null default 0,
    status text not null default 'pending'
        constraint webhook_deliveries_status check (
            status in ('pending', 'succeeded', 'failed', 'dead')
        ),
    next_attempt_at timestamptz,
    response_status int,
    response_snippet text
        constraint webhook_deliveries_snippet_length check (char_length(response_snippet) <= 500),
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    delivered_at timestamptz,
    constraint webhook_deliveries_endpoint_fk foreign key (organization_id, endpoint_id)
        references webhook_endpoints (organization_id, id),
    constraint webhook_deliveries_event_key unique (endpoint_id, event_id)
);

create index webhook_deliveries_endpoint_idx
    on webhook_deliveries (organization_id, endpoint_id, created_at desc);
-- The dispatcher's work list.
create index webhook_deliveries_due_idx on webhook_deliveries (next_attempt_at)
    where status in ('pending', 'failed');
-- The retention job's work list.
create index webhook_deliveries_payload_idx on webhook_deliveries (created_at)
    where payload is not null;
create index webhook_deliveries_entity_idx on webhook_deliveries (organization_id, entity_id)
    where entity_id is not null;
create trigger webhook_deliveries_set_updated_at before update on webhook_deliveries
    for each row execute function set_updated_at();
select crm_enable_org_rls('webhook_deliveries');
-- A delivery log, never deleted by the app: the retention nulls the payload instead.
create trigger crm_block_hard_delete before delete on webhook_deliveries
    for each row execute function crm_block_hard_delete();
revoke delete on webhook_deliveries from crm_app;

-- The outbox reads the change set of the committing transaction (crm.webhooks.outbox).
create index record_events_tx_idx on record_events (organization_id, tx_id);

-- The dispatcher's work list (ids only): organizations with a delivery due now.
create function crm_webhook_due_orgs(p_now timestamptz) returns setof uuid
language sql stable security definer
set search_path = pg_catalog, public
as $$
    select distinct d.organization_id from public.webhook_deliveries d
    where d.status in ('pending', 'failed') and d.next_attempt_at <= p_now
$$;
revoke all on function crm_webhook_due_orgs(timestamptz) from public;
grant execute on function crm_webhook_due_orgs(timestamptz) to crm_app;

-- The retention job's work list (ids only): organizations with a payload older than it.
create function crm_webhook_purge_orgs(p_before timestamptz) returns setof uuid
language sql stable security definer
set search_path = pg_catalog, public
as $$
    select distinct d.organization_id from public.webhook_deliveries d
    where d.payload is not null and d.created_at < p_before
$$;
revoke all on function crm_webhook_purge_orgs(timestamptz) from public;
grant execute on function crm_webhook_purge_orgs(timestamptz) to crm_app;

create policy webhook_deliveries_definer on webhook_deliveries for select to crm_owner
    using (true);

-- "Webhooken {namn} har inaktiverats efter upprepade fel": an in-app notice to the
-- organization's admins when the dispatcher turns an endpoint off (never an email, R1).
alter table notifications drop constraint notifications_type;
alter table notifications add constraint notifications_type check (
    type in (
        'task_assigned', 'task_due', 'reply_received', 'follow_ups_reassigned',
        'final_review_due', 'daily_summary', 'webhook_disabled'
    )
);
alter table notifications drop constraint notifications_entity_type;
alter table notifications add constraint notifications_entity_type check (
    entity_type in ('company', 'person', 'deal', 'task', 'webhook_endpoint')
);
alter table notification_preferences drop constraint notification_preferences_type;
alter table notification_preferences add constraint notification_preferences_type check (
    type in (
        'task_assigned', 'task_due', 'reply_received', 'follow_ups_reassigned',
        'final_review_due', 'daily_summary', 'webhook_disabled'
    )
);
