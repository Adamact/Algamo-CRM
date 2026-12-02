-- Graph change-notification subscriptions (#84). Runs as crm_owner.
--
-- One row per mailbox folder that Microsoft Graph notifies us about. Per user, like
-- mail_accounts and mail_sync_cursors: row-level security on the owner. The webhook runs
-- without a session, so it reaches these rows only through the narrow definer functions
-- below. The client state secret is never stored, only its SHA-256.

create table mail_subscriptions (
    id uuid primary key default gen_random_uuid(),
    mail_account_id uuid not null references mail_accounts (id) on delete cascade,
    user_id uuid not null references users (id),
    -- Well-known `inbox` / `sentitems`, or a Graph folder id (#83).
    folder_id text not null constraint mail_subscriptions_folder check (length(folder_id) <= 300),
    provider_subscription_id text not null
        constraint mail_subscriptions_provider_id check (length(provider_subscription_id) <= 200),
    -- Hex SHA-256 of the random 64-character secret Graph echoes back as clientState.
    client_state_hash text not null
        constraint mail_subscriptions_hash check (client_state_hash ~ '^[0-9a-f]{64}$'),
    expires_at timestamptz not null,
    status text not null default 'active' constraint mail_subscriptions_status check (
        status in ('active', 'failed', 'removed')
    ),
    last_notification_at timestamptz,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    constraint mail_subscriptions_provider_id_key unique (provider_subscription_id)
);

-- One live subscription per mailbox folder.
create unique index mail_subscriptions_folder_key
    on mail_subscriptions (mail_account_id, folder_id) where status = 'active';
create index mail_subscriptions_user_idx on mail_subscriptions (user_id);
create index mail_subscriptions_expires_idx on mail_subscriptions (expires_at)
    where status = 'active';

create trigger mail_subscriptions_set_updated_at before update on mail_subscriptions
    for each row execute function set_updated_at();

alter table mail_subscriptions enable row level security;
alter table mail_subscriptions force row level security;
create policy mail_subscriptions_owner on mail_subscriptions for all
    using (user_id = crm_current_user_id())
    with check (user_id = crm_current_user_id());
-- Replaced subscriptions are removed, not kept: ids and a hash only, no history value.
grant delete on mail_subscriptions to crm_app;

-- The definer functions below read and mark rows across users (crm_owner only).
create policy mail_subscriptions_definer on mail_subscriptions for all to crm_owner
    using (true) with check (true);
create policy mail_sync_cursors_definer_update on mail_sync_cursors for update to crm_owner
    using (true) with check (true);

-- 1. The webhook's lookup: what it needs to verify a notification, nothing else.
create function crm_mail_subscription_lookup(p_provider_subscription_id text)
returns table (mail_account_id uuid, client_state_hash text)
language sql stable security definer
set search_path = pg_catalog, public
as $$
    select s.mail_account_id, s.client_state_hash
    from public.mail_subscriptions s
    where s.provider_subscription_id = p_provider_subscription_id and s.status = 'active'
$$;

-- 2. After the client state was verified: ask for a sync of the subscription's mailbox
-- (the same flag as "Synka nu") and return the ids the sync job is enqueued with.
create function crm_mail_subscription_notified(p_provider_subscription_id text)
returns table (mail_account_id uuid, user_id uuid)
language plpgsql security definer
set search_path = pg_catalog, public
as $$
declare
    sub record;
begin
    update public.mail_subscriptions s set last_notification_at = now()
    where s.provider_subscription_id = p_provider_subscription_id and s.status = 'active'
    returning s.mail_account_id, s.user_id, s.folder_id into sub;
    if not found then
        return;
    end if;
    update public.mail_sync_cursors c set sync_requested_at = now()
    where c.mail_account_id = sub.mail_account_id and c.folder_id = sub.folder_id;
    mail_account_id := sub.mail_account_id;
    user_id := sub.user_id;
    return next;
end
$$;

-- 3. A lifecycle notification said the subscription is gone: mark it, return the ids.
create function crm_mail_subscription_removed(p_provider_subscription_id text)
returns table (mail_account_id uuid, user_id uuid)
language sql security definer
set search_path = pg_catalog, public
as $$
    update public.mail_subscriptions s set status = 'removed'
    where s.provider_subscription_id = p_provider_subscription_id and s.status = 'active'
    returning s.mail_account_id, s.user_id
$$;

-- 4. The daily job's work list, ids only: active mailboxes that sync for at least one
-- organization and lack a subscription for the inbox or sent items, have one expiring
-- before `p_before` or a failed one, or have a synced folder (#83) without one.
create function crm_mail_subscription_work(p_before timestamptz, p_limit int)
returns table (mail_account_id uuid, user_id uuid)
language sql stable security definer
set search_path = pg_catalog, public
as $$
    select a.id, a.user_id
    from public.mail_accounts a
    where a.status = 'active' and a.deleted_at is null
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

revoke execute on function crm_mail_subscription_lookup(text) from public;
revoke execute on function crm_mail_subscription_notified(text) from public;
revoke execute on function crm_mail_subscription_removed(text) from public;
revoke execute on function crm_mail_subscription_work(timestamptz, int) from public;
grant execute on function crm_mail_subscription_lookup(text) to crm_app;
grant execute on function crm_mail_subscription_notified(text) to crm_app;
grant execute on function crm_mail_subscription_removed(text) to crm_app;
grant execute on function crm_mail_subscription_work(timestamptz, int) to crm_app;

-- 5. Polling stays as the safety net (#76). A mailbox whose inbox and sent items both
-- have a healthy subscription is polled every 15 minutes instead of every 5, unless a
-- notification (or "Synka nu") asked for a sync. Otherwise as in migration 0024.
create or replace function crm_mail_due_mailboxes(p_limit int)
returns table (mail_account_id uuid, user_id uuid)
language sql stable security definer
set search_path = pg_catalog, public
as $$
    select a.id, a.user_id
    from public.mail_accounts a
    where a.status = 'active'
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
