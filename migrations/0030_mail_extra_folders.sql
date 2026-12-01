-- Extra Outlook folders to sync (#83): a property of the mailbox (user-level), so it lives
-- on mail_accounts. Each entry is {"id": <immutable folder id>, "name": <display name>,
-- "missing": true when the folder was deleted in Outlook}. The sync keeps one
-- mail_sync_cursors row per selected folder (#76).

alter table mail_accounts add column extra_folders jsonb not null default '[]'
    constraint mail_accounts_extra_folders_array check (jsonb_typeof(extra_folders) = 'array');

-- History of the selection (R4). mail_accounts has no organization, so like its status
-- (#67) the change is recorded in every organization the mailbox feeds, with the
-- transaction's actor: the user who saved, or the mail sync when a folder disappeared.
create function crm_mail_account_folders_history() returns trigger
language plpgsql security definer
set search_path = pg_catalog, public
as $$
declare
    link record;
    previous text := current_setting('app.org_id', true);
begin
    if new.extra_folders is not distinct from old.extra_folders then
        return new;
    end if;
    for link in
        select distinct l.organization_id
        from public.mail_account_org_links l
        where l.mail_account_id = new.id and l.deleted_at is null
    loop
        perform set_config('app.org_id', link.organization_id::text, true);
        insert into public.record_events
            (organization_id, entity_type, entity_id, action, field, old_value, new_value,
             actor_type, actor_user_id, source, request_id, tx_id)
        values
            (link.organization_id, 'mail_account', new.id, 'updated', 'extra_folders',
             old.extra_folders, new.extra_folders,
             coalesce(nullif(current_setting('app.actor_type', true), ''), 'system'),
             crm_current_user_id(),
             coalesce(nullif(current_setting('app.source', true), ''), 'system'),
             nullif(current_setting('app.request_id', true), ''), txid_current());
    end loop;
    perform set_config('app.org_id', coalesce(previous, ''), true);
    return new;
end
$$;

revoke execute on function crm_mail_account_folders_history() from public;
grant execute on function crm_mail_account_folders_history() to crm_app;

create trigger mail_accounts_folders_history after update of extra_folders on mail_accounts
    for each row execute function crm_mail_account_folders_history();
