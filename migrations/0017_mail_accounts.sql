-- Mailbox connections (#67): a mailbox belongs to a user (one consent, one token, one sync
-- per mailbox), and each organization gets mail only through an explicit per-org link.
-- Runs as crm_owner. Docs: docs/email/mail-accounts.md.

-- 1. mail_accounts: the user's connected mailbox. Identity and status only, never business
-- data, so it is user-scoped (GLOBAL_TABLES with a reason) with its own RLS on the user.
create table mail_accounts (
    id uuid primary key default gen_random_uuid(),
    user_id uuid not null references users (id),
    provider text not null constraint mail_accounts_provider check (provider in ('microsoft', 'google')),
    -- Lower-cased like users.email (crm.core.text.normalize_email); matched exactly.
    email_address text not null
        constraint mail_accounts_email_lower check (email_address = lower(email_address)),
    display_name text,
    -- Entra object id (oid), later Google sub; the tenant id (tid) for Microsoft.
    provider_account_id text not null,
    provider_tenant_id text,
    granted_scopes text[] not null default '{}',
    status text not null default 'active'
        constraint mail_accounts_status check (
            status in ('active', 'needs_reauth', 'consent_required', 'disconnected')
        ),
    status_reason text,
    auth_failed_at timestamptz,
    last_synced_at timestamptz,
    sync_locked_until timestamptz,
    -- Provider specifics that do not belong in the shared model.
    provider_metadata jsonb not null default '{}',
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    deleted_at timestamptz
);

-- One CRM user per mailbox ("Den här brevlådan är redan ansluten av en annan användare").
create unique index mail_accounts_provider_account_key
    on mail_accounts (provider, provider_account_id) where deleted_at is null;
create index mail_accounts_user_idx on mail_accounts (user_id) where deleted_at is null;

create trigger mail_accounts_set_updated_at before update on mail_accounts
    for each row execute function set_updated_at();

alter table mail_accounts enable row level security;
alter table mail_accounts force row level security;
-- The app role sees and changes only the current user's mailboxes (app.user_id).
create policy mail_accounts_owner on mail_accounts for all
    using (user_id = crm_current_user_id())
    with check (user_id = crm_current_user_id());

-- Disconnects are soft (status, deleted_at); the credentials row is what gets shredded.
revoke delete on mail_accounts from crm_app;

-- 2. mail_account_org_links: which organizations receive mail from which mailbox.
-- Org-scoped like every business table (#15): organization_id, RLS, history, soft delete.
create table mail_account_org_links (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references organizations (id) on delete restrict,
    mail_account_id uuid not null references mail_accounts (id),
    user_id uuid not null references users (id),
    sync_enabled boolean not null default true,
    status text not null default 'active'
        constraint mail_account_org_links_status check (status in ('active', 'paused', 'removed')),
    backfill_status text not null default 'pending'
        constraint mail_account_org_links_backfill check (
            backfill_status in ('pending', 'running', 'done', 'failed')
        ),
    created_at timestamptz not null default now(),
    created_by_user_id uuid references users (id),
    updated_at timestamptz not null default now(),
    updated_by_user_id uuid references users (id),
    deleted_at timestamptz
);

create unique index mail_account_org_links_key
    on mail_account_org_links (organization_id, mail_account_id) where deleted_at is null;
create index mail_account_org_links_org_idx
    on mail_account_org_links (organization_id, deleted_at);
create index mail_account_org_links_account_idx on mail_account_org_links (mail_account_id);

create trigger mail_account_org_links_set_updated_at before update on mail_account_org_links
    for each row execute function set_updated_at();

select crm_enable_org_rls('mail_account_org_links');
-- Field history (sync_enabled, status, backfill), hard-delete block, no DELETE for crm_app.
select crm_track_history('mail_account_org_links', 'mail_account_link');

-- 3. mail_account_credentials: the encrypted tokens, 1:1 with mail_accounts, user-scoped.
-- Values are Fernet tokens from the keyring (#108), bound to row and column; the database
-- never sees a key (no pgcrypto). Hard-deleted on full disconnect (crypto-shredding, #70):
-- tokens are secret material, not a business record, so R4 soft delete does not apply.
create table mail_account_credentials (
    mail_account_id uuid primary key references mail_accounts (id) on delete cascade,
    user_id uuid not null references users (id),
    access_token_enc text not null,
    refresh_token_enc text not null,
    access_token_expires_at timestamptz not null,
    refresh_token_rotated_at timestamptz not null,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

create trigger mail_account_credentials_set_updated_at before update on mail_account_credentials
    for each row execute function set_updated_at();

alter table mail_account_credentials enable row level security;
alter table mail_account_credentials force row level security;
create policy mail_account_credentials_owner on mail_account_credentials for all
    using (user_id = crm_current_user_id())
    with check (user_id = crm_current_user_id());

-- Crypto-shredding on disconnect (#70) deletes the row.
grant delete on mail_account_credentials to crm_app;

-- 4. History of a mailbox's status (R4). mail_accounts has no organization, so a status
-- change is recorded in the history of every organization the mailbox is linked to, with
-- the transaction's actor (the sync job runs as the system, source "email-sync").
create function crm_mail_account_status_history() returns trigger
language plpgsql security definer
set search_path = pg_catalog, public
as $$
declare
    link record;
    previous text := current_setting('app.org_id', true);
begin
    if new.status is not distinct from old.status then
        return new;
    end if;
    for link in
        select distinct l.organization_id
        from public.mail_account_org_links l
        where l.mail_account_id = new.id and l.deleted_at is null
    loop
        -- record_events is org-scoped (FORCE RLS binds the owner too).
        perform set_config('app.org_id', link.organization_id::text, true);
        insert into public.record_events
            (organization_id, entity_type, entity_id, action, field, old_value, new_value,
             actor_type, actor_user_id, source, request_id, tx_id)
        values
            (link.organization_id, 'mail_account', new.id, 'updated', 'status',
             to_jsonb(old.status), to_jsonb(new.status),
             coalesce(nullif(current_setting('app.actor_type', true), ''), 'system'),
             crm_current_user_id(),
             coalesce(nullif(current_setting('app.source', true), ''), 'system'),
             nullif(current_setting('app.request_id', true), ''), txid_current());
    end loop;
    perform set_config('app.org_id', coalesce(previous, ''), true);
    return new;
end
$$;

revoke execute on function crm_mail_account_status_history() from public;
-- A trigger function cannot be called directly; the grant follows the definer convention.
grant execute on function crm_mail_account_status_history() to crm_app;

-- The trigger runs without an organization in context (a sync job is user-level), so its
-- definer needs to see every link of the mailbox; read-only, for crm_owner only.
create policy mail_account_org_links_definer_read on mail_account_org_links for select
    to crm_owner using (true);

create trigger mail_accounts_status_history after update of status on mail_accounts
    for each row execute function crm_mail_account_status_history();

-- 5. The links of the current organization with their mailbox's address and status, for
-- the organization's admins (#67). Never tokens; never another organization's links.
-- mail_accounts is visible to the app role only for the current user, so this definer
-- function reads it; the definer (crm_owner) gets a read-only policy for that.
create policy mail_accounts_definer_read on mail_accounts for select to crm_owner
    using (true);

create function crm_mail_links_in_org() returns table (
    link_id uuid,
    user_id uuid,
    mail_account_id uuid,
    email_address text,
    provider text,
    account_status text,
    last_synced_at timestamptz,
    sync_enabled boolean,
    link_status text,
    backfill_status text
)
language sql stable security definer
set search_path = pg_catalog, public
as $$
    select l.id, l.user_id, l.mail_account_id, a.email_address, a.provider, a.status,
           a.last_synced_at, l.sync_enabled, l.status, l.backfill_status
    from public.mail_account_org_links l
    join public.mail_accounts a on a.id = l.mail_account_id
    where l.organization_id = crm_current_org_id() and l.deleted_at is null
    order by a.email_address
$$;

revoke execute on function crm_mail_links_in_org() from public;
grant execute on function crm_mail_links_in_org() to crm_app;
