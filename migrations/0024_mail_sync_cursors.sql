-- Mail sync (#76): per-mailbox, per-folder Graph delta cursors, and the narrow function
-- the worker's tick uses to find mailboxes that are due. Runs as crm_owner.

-- 1. mail_sync_cursors: user-level like mail_accounts (#67). Only Graph cursor URLs and
-- bookkeeping; no business data.
create table mail_sync_cursors (
    id uuid primary key default gen_random_uuid(),
    mail_account_id uuid not null references mail_accounts (id) on delete cascade,
    user_id uuid not null references users (id),
    -- Well-known `inbox` / `sentitems`, or a Graph folder id (#83).
    folder_id text not null constraint mail_sync_cursors_folder check (length(folder_id) <= 300),
    delta_link text,
    next_link text,
    initial_sync_completed_at timestamptz,
    last_run_at timestamptz,
    -- An error code only (`http_500`, `ErrorItemNotFound`), never a message or body.
    last_error text constraint mail_sync_cursors_last_error check (length(last_error) <= 100),
    consecutive_failures int not null default 0,
    throttled_until timestamptz,
    -- "Synka nu" (and later webhooks, #84).
    sync_requested_at timestamptz,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    constraint mail_sync_cursors_folder_key unique (mail_account_id, folder_id)
);

create index mail_sync_cursors_user_idx on mail_sync_cursors (user_id);

create trigger mail_sync_cursors_set_updated_at before update on mail_sync_cursors
    for each row execute function set_updated_at();

alter table mail_sync_cursors enable row level security;
alter table mail_sync_cursors force row level security;
create policy mail_sync_cursors_owner on mail_sync_cursors for all
    using (user_id = crm_current_user_id())
    with check (user_id = crm_current_user_id());
-- A resync clears cursors; deleting the row is the cleanest reset (cursor URLs only).
grant delete on mail_sync_cursors to crm_app;

-- The tick's definer function reads cursors across users (read-only, crm_owner only).
create policy mail_sync_cursors_definer_read on mail_sync_cursors for select to crm_owner
    using (true);

-- 2. The mailboxes that are due for a sync, oldest first: active, not leased, with at
-- least one active link that syncs, and not throttled on every folder. Returns ids only:
-- the app role still cannot read other users' mailboxes (RLS), this is the one narrow
-- cross-user read the worker needs.
create function crm_mail_due_mailboxes(p_limit int)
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
    order by a.last_synced_at nulls first, a.id
    limit greatest(least(p_limit, 500), 0)
$$;

revoke execute on function crm_mail_due_mailboxes(int) from public;
grant execute on function crm_mail_due_mailboxes(int) to crm_app;
