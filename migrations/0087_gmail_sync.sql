-- Gmail metadata sync (#125): sent and reply detection for a Gmail or Google Workspace
-- mailbox from message headers, with the one Gmail scope ADR 0004 allows,
-- `gmail.metadata` (headers and labels: no bodies, and it cannot send). Runs as
-- crm_owner. Docs: docs/email/gmail.md.
--
-- The mailbox is a mail_accounts row with provider 'google' (allowed since #67); its
-- access and refresh tokens go in mail_account_credentials, encrypted with the token
-- keyring like the Microsoft ones, so a disconnect and the offboarding shred
-- (crm_mail_offboard_shred) delete them the same way. Messages go into the shared,
-- provider-neutral message tables (#77).

-- 1. "Anslut Gmail" is its own OAuth flow: a sign-in or Outlook state is never accepted by
-- the Gmail callback, nor the other way round.
alter table oauth_states drop constraint oauth_states_purpose_check;
alter table oauth_states add constraint oauth_states_purpose_check
    check (purpose in ('sign_in', 'connect_mailbox', 'invite', 'connect_fortnox',
                       'google_sign_in', 'connect_gmail'));

-- 2. Outreach noticed by the Gmail sync (the history actor is "Gmail-synk").
alter table outreach_events drop constraint outreach_events_source;
alter table outreach_events add constraint outreach_events_source check (
    source in ('graph', 'imap', 'gmail', 'manual', 'import')
);

-- 3. Where the sync of each Gmail mailbox stands. User-level like mail_sync_cursors (#76)
-- and imap_sync_states (#126): a history id and bookkeeping, never addresses, subjects
-- or bodies.
create table gmail_sync_states (
    mail_account_id uuid primary key references mail_accounts (id) on delete cascade,
    user_id uuid not null references users (id),
    -- Gmail's historyId (a decimal number as text): where the next history.list starts.
    history_id text constraint gmail_sync_states_history_id check (history_id ~ '^[0-9]{1,30}$'),
    -- The last full read of the last 30 days (the first sync, or after history expired).
    last_full_sync_at timestamptz,
    status text not null default 'pending' constraint gmail_sync_states_status check (
        status in ('pending', 'ok', 'resyncing', 'failed', 'auth_failed')
    ),
    failure_count integer not null default 0,
    retry_after timestamptz,
    -- An error code only (`rate_limited`, `unavailable`, `history_expired`), never a message.
    last_error text constraint gmail_sync_states_last_error check (char_length(last_error) <= 100),
    last_polled_at timestamptz,
    last_success_at timestamptz,
    -- "Synka nu": at most once a minute.
    sync_requested_at timestamptz,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

create index gmail_sync_states_user_idx on gmail_sync_states (user_id);

create trigger gmail_sync_states_set_updated_at before update on gmail_sync_states
    for each row execute function set_updated_at();

alter table gmail_sync_states enable row level security;
alter table gmail_sync_states force row level security;
create policy gmail_sync_states_owner on gmail_sync_states for all
    using (user_id = crm_current_user_id())
    with check (user_id = crm_current_user_id());
-- A disconnect forgets where the sync stood.
grant delete on gmail_sync_states to crm_app;
-- The tick's definer function reads the states across users (read-only, crm_owner only).
create policy gmail_sync_states_definer_read on gmail_sync_states for select to crm_owner
    using (true);

-- 4. The Gmail mailboxes due for a sync (the tick runs every 5 minutes), oldest first:
-- active, not leased by a running sync, with at least one active link that syncs, and
-- not backing off. Ids only.
create function crm_gmail_due_mailboxes(p_limit int)
returns table (mail_account_id uuid, user_id uuid)
language sql stable security definer
set search_path = pg_catalog, public
as $$
    select a.id, a.user_id
    from public.mail_accounts a
    left join public.gmail_sync_states s on s.mail_account_id = a.id
    where a.provider = 'google'
      and a.status = 'active'
      and a.deleted_at is null
      and (a.sync_locked_until is null or a.sync_locked_until < now())
      and exists (
          select 1 from public.mail_account_org_links l
          where l.mail_account_id = a.id and l.deleted_at is null
            and l.status = 'active' and l.sync_enabled
      )
      and (s.retry_after is null or s.retry_after <= now())
    order by a.last_synced_at nulls first, a.id
    limit greatest(least(p_limit, 500), 0)
$$;

revoke execute on function crm_gmail_due_mailboxes(int) from public;
grant execute on function crm_gmail_due_mailboxes(int) to crm_app;
