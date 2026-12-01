-- Mailbox lifecycle (#70): the organizations a mailbox feeds, and crypto-shredding a
-- departed member's mailbox once no organization uses it any more.

-- 1. The organizations the current user's mailbox is linked to. mail_account_org_links
-- is org-scoped, so a full disconnect ("Koppla från Outlook") cannot see the links in the
-- user's other organizations; this definer function returns their ids, and only for a
-- mailbox the current user owns.
create function crm_mail_link_orgs(p_mail_account_id uuid) returns setof uuid
language sql stable security definer
set search_path = pg_catalog, public
as $$
    select distinct l.organization_id
    from public.mail_account_org_links l
    join public.mail_accounts a on a.id = l.mail_account_id
    where l.mail_account_id = p_mail_account_id
      and a.user_id = crm_current_user_id()
      and a.deleted_at is null
      and l.deleted_at is null
$$;

revoke execute on function crm_mail_link_orgs(uuid) from public;
grant execute on function crm_mail_link_orgs(uuid) to crm_app;

-- 2. Member offboarding: after an admin removed a member (their link in this organization
-- is already removed in the same transaction), every mailbox of that member that no
-- organization uses any more is disconnected and its tokens are deleted. Callable only
-- for someone who is a member of the current organization but no longer an active one:
-- no organization can shred the mailbox of a user it does not have, or of an active one.
-- Messages are not touched; they stay with the organization (#70).
create policy mail_accounts_definer_offboard on mail_accounts for update to crm_owner
    using (true) with check (true);
-- DELETE ... WHERE under RLS also needs the row to be visible (a select policy). The
-- values are Fernet ciphertext; the database never holds a key.
create policy mail_account_credentials_definer_shred on mail_account_credentials
    for delete to crm_owner using (true);
create policy mail_account_credentials_definer_read on mail_account_credentials
    for select to crm_owner using (true);

create function crm_mail_offboard_shred(p_user_id uuid) returns integer
language plpgsql security definer
set search_path = pg_catalog, public
as $$
declare
    shredded integer := 0;
    account record;
begin
    if crm_current_org_id() is null then
        raise exception 'crm_mail_offboard_shred needs an organization in context';
    end if;
    if not exists (
        select 1 from public.memberships m
        where m.organization_id = crm_current_org_id()
          and m.user_id = p_user_id
          and m.status <> 'active'
    ) then
        raise exception 'not a departed member of this organization';
    end if;
    for account in
        select a.id from public.mail_accounts a
        where a.user_id = p_user_id and a.deleted_at is null
          and not exists (
              select 1 from public.mail_account_org_links l
              where l.mail_account_id = a.id and l.deleted_at is null
          )
    loop
        update public.mail_accounts
            set status = 'disconnected', status_reason = 'member_removed', deleted_at = now()
            where id = account.id;
        delete from public.mail_account_credentials where mail_account_id = account.id;
        shredded := shredded + 1;
    end loop;
    return shredded;
end
$$;

revoke execute on function crm_mail_offboard_shred(uuid) from public;
grant execute on function crm_mail_offboard_shred(uuid) to crm_app;
