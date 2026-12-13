-- Kalender (#127): read-only calendar metadata from a member's Microsoft 365 calendar,
-- matched to Kontaktpersoner and shown on records. Runs as crm_owner.
--
-- Never bodies or attachments (Calendars.ReadBasic), never private events, never events
-- where every participant is a member of the organization. Nothing is ever written to a
-- calendar (no Calendars.ReadWrite, R1).

-- 1. Per organization: whether the member's calendar feeds it ("Anslut kalender") and
-- what it shares ("Dela med organisationen": subject, or time and participants only).
alter table mail_account_org_links
    add column calendar_enabled boolean not null default false,
    add column calendar_share text not null default 'subject'
        constraint mail_account_org_links_calendar_share
            check (calendar_share in ('subject', 'time_only'));

-- 2. Events, per organization: a meeting synced by two members is two rows (one per
-- mailbox); the timeline shows it once per iCalUId.
create table calendar_events (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references organizations (id),
    mail_account_id uuid not null references mail_accounts (id),
    -- Graph's immutable id (Prefer: IdType="ImmutableId").
    external_id text not null constraint calendar_events_external_id check (
        char_length(external_id) between 1 and 512
    ),
    -- Different for each occurrence of a series in Graph.
    ical_uid text constraint calendar_events_ical_uid check (char_length(ical_uid) <= 1024),
    series_master_id text
        constraint calendar_events_series_master_id check (char_length(series_master_id) <= 512),
    -- Null when the member shares time and participants only.
    subject text constraint calendar_events_subject check (char_length(subject) <= 500),
    starts_at timestamptz not null,
    ends_at timestamptz not null,
    is_all_day boolean not null default false,
    is_cancelled boolean not null default false,
    organizer_email text constraint calendar_events_organizer check (
        char_length(organizer_email) <= 320
    ),
    is_online_meeting boolean not null default false,
    show_as text constraint calendar_events_show_as check (char_length(show_as) <= 40),
    external_last_modified_at timestamptz,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    created_by_user_id uuid references users (id),
    updated_by_user_id uuid references users (id),
    deleted_at timestamptz,
    deleted_by_user_id uuid references users (id),
    constraint calendar_events_org_id_key unique (organization_id, id),
    constraint calendar_events_external_key unique (organization_id, mail_account_id, external_id),
    constraint calendar_events_time check (ends_at >= starts_at)
);

create index calendar_events_ical_idx on calendar_events (organization_id, ical_uid);
create index calendar_events_account_idx on calendar_events (organization_id, mail_account_id);
create index calendar_events_starts_idx on calendar_events (organization_id, starts_at);
create trigger calendar_events_set_updated_at before update on calendar_events
    for each row execute function set_updated_at();
select crm_enable_org_rls('calendar_events');
-- What changed about a meeting (moved, cancelled, removed) is history; Graph's bookkeeping
-- is not.
select crm_track_history(
    'calendar_events', 'calendar_event', array['external_last_modified_at', 'series_master_id']
);

-- 3. Participants: lower-case addresses, matched to this organization's contacts and
-- members only.
create table calendar_event_participants (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references organizations (id),
    event_id uuid not null,
    email text not null constraint calendar_event_participants_email check (
        char_length(email) between 3 and 320 and email = lower(email)
    ),
    display_name text
        constraint calendar_event_participants_name check (char_length(display_name) <= 300),
    person_id uuid,
    user_id uuid references users (id),
    response_status text
        constraint calendar_event_participants_response check (char_length(response_status) <= 40),
    is_organizer boolean not null default false,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    created_by_user_id uuid references users (id),
    updated_by_user_id uuid references users (id),
    deleted_at timestamptz,
    deleted_by_user_id uuid references users (id),
    constraint calendar_event_participants_org_id_key unique (organization_id, id),
    constraint calendar_event_participants_event_fkey foreign key (organization_id, event_id)
        references calendar_events (organization_id, id),
    constraint calendar_event_participants_person_fkey foreign key (organization_id, person_id)
        references people (organization_id, id)
);

create unique index calendar_event_participants_email_key
    on calendar_event_participants (event_id, email) where deleted_at is null;
create index calendar_event_participants_event_idx
    on calendar_event_participants (organization_id, event_id);
create index calendar_event_participants_person_idx
    on calendar_event_participants (organization_id, person_id);
create index calendar_event_participants_email_idx
    on calendar_event_participants (organization_id, email);
create trigger calendar_event_participants_set_updated_at
    before update on calendar_event_participants
    for each row execute function set_updated_at();
select crm_enable_org_rls('calendar_event_participants');
select crm_track_history(
    'calendar_event_participants', 'calendar_event_participant',
    array['display_name', 'response_status']
);

-- A GDPR erasure (#116) deletes the subject's participant rows, and meetings with no
-- other external participant (the subject line may name them).
insert into gdpr_erasable_tables (table_name) values
    ('calendar_event_participants'), ('calendar_events');

-- 4. Sync state per mailbox: user-level like mail_sync_cursors. The delta link carries
-- Graph's sync state, so it is encrypted (keyring, bound to the row).
create table calendar_sync_states (
    mail_account_id uuid primary key references mail_accounts (id) on delete cascade,
    user_id uuid not null references users (id),
    delta_link_enc text,
    next_link_enc text,
    window_start timestamptz,
    window_end timestamptz,
    status text not null default 'pending' constraint calendar_sync_states_status check (
        status in ('pending', 'synced', 'partial', 'failing', 'needs_consent')
    ),
    -- An error code only, never a message.
    last_error text constraint calendar_sync_states_last_error check (char_length(last_error) <= 100),
    failure_count integer not null default 0,
    retry_after timestamptz,
    locked_until timestamptz,
    last_synced_at timestamptz,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

create index calendar_sync_states_user_idx on calendar_sync_states (user_id);
create trigger calendar_sync_states_set_updated_at before update on calendar_sync_states
    for each row execute function set_updated_at();
alter table calendar_sync_states enable row level security;
alter table calendar_sync_states force row level security;
create policy calendar_sync_states_owner on calendar_sync_states for all
    using (user_id = crm_current_user_id())
    with check (user_id = crm_current_user_id());
-- A reset is deleting the row (cursor state only).
grant delete on calendar_sync_states to crm_app;
create policy calendar_sync_states_definer_read on calendar_sync_states for select to crm_owner
    using (true);

-- 5. The mailboxes whose calendar is due, oldest sync first: active, with at least one
-- active link that has the calendar on, not leased, not throttled, and not synced in the
-- last 10 minutes. Ids only.
create function crm_calendar_due_mailboxes(p_limit int)
returns table (mail_account_id uuid, user_id uuid)
language sql stable security definer
set search_path = pg_catalog, public
as $$
    select a.id, a.user_id
    from public.mail_accounts a
    left join public.calendar_sync_states s on s.mail_account_id = a.id
    where a.status = 'active'
      and a.deleted_at is null
      and exists (
          select 1 from public.mail_account_org_links l
          where l.mail_account_id = a.id and l.deleted_at is null
            and l.status = 'active' and l.calendar_enabled
      )
      and (s.locked_until is null or s.locked_until < now())
      and (s.retry_after is null or s.retry_after <= now())
      and (s.last_synced_at is null or s.last_synced_at < now() - interval '10 minutes')
    order by s.last_synced_at nulls first, a.id
    limit greatest(least(p_limit, 500), 0)
$$;

revoke execute on function crm_calendar_due_mailboxes(int) from public;
grant execute on function crm_calendar_due_mailboxes(int) to crm_app;
