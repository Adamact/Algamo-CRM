-- IMAP mailboxes (#126): drafts appended to the member's own Drafts folder, and sent and
-- reply detection from the headers of the Sent folder and the inbox. Runs as crm_owner.
--
-- SMTP is never configured, stored or used (R1): the CRM cannot send through an IMAP
-- mailbox. The password is encrypted with the token keyring (#108) like the Microsoft
-- tokens, in the same credentials table, so a full disconnect and the offboarding shred
-- (crm_mail_offboard_shred) delete it the same way. Docs: docs/email/imap.md.

-- 1. The mailbox model (#67) gets provider 'imap' and the connection's plain settings.
alter table mail_accounts drop constraint mail_accounts_provider;
alter table mail_accounts add constraint mail_accounts_provider
    check (provider in ('microsoft', 'google', 'imap'));

alter table mail_accounts
    add column imap_host text
        constraint mail_accounts_imap_host check (char_length(imap_host) between 1 and 253),
    add column imap_port integer
        constraint mail_accounts_imap_port check (imap_port between 1 and 65535),
    add column imap_username text
        constraint mail_accounts_imap_username check (char_length(imap_username) between 1 and 320),
    -- Folder names as the server spells them (IMAP modified UTF-7 decoded to text).
    add column imap_drafts_folder text
        constraint mail_accounts_imap_drafts_folder check (char_length(imap_drafts_folder) <= 500),
    add column imap_sent_folder text
        constraint mail_accounts_imap_sent_folder check (char_length(imap_sent_folder) <= 500),
    add constraint mail_accounts_imap_settings check (
        provider <> 'imap'
        or (imap_host is not null and imap_port is not null and imap_username is not null)
    );

-- 2. The password, encrypted (Fernet, bound to row and column). The token columns stay
-- required for the OAuth providers; an IMAP row has only the password.
alter table mail_account_credentials
    add column password_enc text,
    alter column access_token_enc drop not null,
    alter column refresh_token_enc drop not null,
    alter column access_token_expires_at drop not null,
    alter column refresh_token_rotated_at drop not null,
    add constraint mail_account_credentials_kind check (
        password_enc is not null
        or (
            access_token_enc is not null and refresh_token_enc is not null
            and access_token_expires_at is not null and refresh_token_rotated_at is not null
        )
    );

-- 3. A draft appended to the IMAP Drafts folder: no link to open, the member opens it in
-- their own mail program ("Utkastet ligger i mappen Utkast i ditt e-postprogram").
alter table email_drafts drop constraint email_drafts_open_method;
alter table email_drafts add constraint email_drafts_open_method check (
    open_method in ('outlook_web', 'gmail', 'imap_draft', 'eml', 'mailto', 'clipboard')
);
alter table email_drafts drop constraint email_drafts_outlook_has_mailbox;
alter table email_drafts add constraint email_drafts_outlook_has_mailbox check (
    open_method not in ('outlook_web', 'imap_draft') or mail_account_id is not null
);

-- 4. Outreach noticed by the IMAP poll (the history actor is "IMAP-synk").
alter table outreach_events drop constraint outreach_events_source;
alter table outreach_events add constraint outreach_events_source check (
    source in ('graph', 'imap', 'manual', 'import')
);

-- 5. Where the poll of each folder stands. User-level like mail_sync_cursors (#76):
-- UIDs and bookkeeping only, never addresses, subjects or bodies.
create table imap_sync_states (
    mail_account_id uuid not null references mail_accounts (id) on delete cascade,
    user_id uuid not null references users (id),
    -- `inbox` or `sentitems`, the names the provider-neutral ingest uses.
    folder text not null constraint imap_sync_states_folder check (folder in ('inbox', 'sentitems')),
    uid_validity bigint,
    last_uid bigint not null default 0,
    status text not null default 'pending' constraint imap_sync_states_status check (
        status in ('pending', 'ok', 'failing')
    ),
    failure_count integer not null default 0,
    retry_after timestamptz,
    -- An error code only (`auth_failed`, `timeout`, `folder_missing`), never a message.
    last_error text constraint imap_sync_states_last_error check (char_length(last_error) <= 100),
    last_polled_at timestamptz,
    last_success_at timestamptz,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    primary key (mail_account_id, folder)
);

create index imap_sync_states_user_idx on imap_sync_states (user_id);

create trigger imap_sync_states_set_updated_at before update on imap_sync_states
    for each row execute function set_updated_at();

alter table imap_sync_states enable row level security;
alter table imap_sync_states force row level security;
create policy imap_sync_states_owner on imap_sync_states for all
    using (user_id = crm_current_user_id())
    with check (user_id = crm_current_user_id());
-- A changed folder (a new Sent folder, a reconnect) starts that folder afresh.
grant delete on imap_sync_states to crm_app;
-- The tick's definer function reads the states across users (read-only, crm_owner only).
create policy imap_sync_states_definer_read on imap_sync_states for select to crm_owner
    using (true);

-- 6. The IMAP mailboxes due for a poll (every 10 minutes), oldest first: active, with at
-- least one active link that syncs, and not backing off on every folder. Ids only.
create function crm_imap_due_mailboxes(p_limit int)
returns table (mail_account_id uuid, user_id uuid)
language sql stable security definer
set search_path = pg_catalog, public
as $$
    select a.id, a.user_id
    from public.mail_accounts a
    where a.provider = 'imap'
      and a.status = 'active'
      and a.deleted_at is null
      and exists (
          select 1 from public.mail_account_org_links l
          where l.mail_account_id = a.id and l.deleted_at is null
            and l.status = 'active' and l.sync_enabled
      )
      and not (
          exists (select 1 from public.imap_sync_states s where s.mail_account_id = a.id)
          and not exists (
              select 1 from public.imap_sync_states s
              where s.mail_account_id = a.id
                and (s.retry_after is null or s.retry_after <= now())
          )
      )
    order by a.last_synced_at nulls first, a.id
    limit greatest(least(p_limit, 500), 0)
$$;

revoke execute on function crm_imap_due_mailboxes(int) from public;
grant execute on function crm_imap_due_mailboxes(int) to crm_app;

-- 7. The Microsoft Graph sync (#76) and its change notifications (#84) never touch an
-- IMAP mailbox: the same functions as in migration 0049, limited to provider microsoft.
create or replace function crm_mail_due_mailboxes(p_limit int)
returns table (mail_account_id uuid, user_id uuid)
language sql stable security definer
set search_path = pg_catalog, public
as $$
    select a.id, a.user_id
    from public.mail_accounts a
    where a.provider = 'microsoft'
      and a.status = 'active'
      and a.deleted_at is null
      and (a.sync_locked_until is null or a.sync_locked_until < now())
      and exists (
          select 1 from public.mail_account_org_links l
          where l.mail_account_id = a.id and l.deleted_at is null
            and l.status = 'active' and l.sync_enabled
      )
      and not (
          exists (select 1 from public.mail_sync_cursors c where c.mail_account_id = a.id)
          and not exists (
              select 1 from public.mail_sync_cursors c
              where c.mail_account_id = a.id
                and (c.throttled_until is null or c.throttled_until <= now())
          )
      )
      and not (
          a.last_synced_at is not null
          and a.last_synced_at > now() - interval '15 minutes'
          and (
              select count(*) from public.mail_subscriptions s
              where s.mail_account_id = a.id and s.status = 'active'
                and s.expires_at > now() and s.folder_id in ('inbox', 'sentitems')
          ) = 2
          and not exists (
              select 1 from public.mail_sync_cursors c
              where c.mail_account_id = a.id and c.sync_requested_at is not null
          )
      )
    order by a.last_synced_at nulls first, a.id
    limit greatest(least(p_limit, 500), 0)
$$;

create or replace function crm_mail_subscription_work(p_before timestamptz, p_limit int)
returns table (mail_account_id uuid, user_id uuid)
language sql stable security definer
set search_path = pg_catalog, public
as $$
    select a.id, a.user_id
    from public.mail_accounts a
    where a.provider = 'microsoft'
      and a.status = 'active' and a.deleted_at is null
      and exists (
          select 1 from public.mail_account_org_links l
          where l.mail_account_id = a.id and l.deleted_at is null
            and l.status = 'active' and l.sync_enabled
      )
      and (
          (
              select count(*) from public.mail_subscriptions s
              where s.mail_account_id = a.id and s.status = 'active'
                and s.folder_id in ('inbox', 'sentitems')
          ) < 2
          or exists (
              select 1 from public.mail_subscriptions s
              where s.mail_account_id = a.id
                and (s.status = 'failed' or (s.status = 'active' and s.expires_at < p_before))
          )
          or exists (
              select 1 from public.mail_sync_cursors c
              where c.mail_account_id = a.id and not exists (
                  select 1 from public.mail_subscriptions s
                  where s.mail_account_id = a.id and s.folder_id = c.folder_id
                    and s.status = 'active'
              )
          )
      )
    order by a.id
    limit greatest(least(p_limit, 500), 0)
$$;
