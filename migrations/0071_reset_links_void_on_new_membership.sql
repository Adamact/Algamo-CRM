-- Void open password reset links when a user gains an active membership (security review
-- 2026-12-12). Runs as crm_owner.
--
-- An organization's admin may make a reset link only for a member who belongs to that
-- organization alone (crm.tenant.members.reset_link_problem), because the link signs in
-- as the whole user. The check runs when the link is made; within the link's 60 minutes
-- the member could join another organization (an invitation, a reactivation) and the
-- admin would then reach that organization too. Every path that makes a membership
-- active passes this trigger, so the link dies as the user joins. A link from the
-- platform admin or the CLI is voided as well: rare, and a new one is quickly made.

create function crm_void_reset_links_on_membership() returns trigger
language plpgsql security definer
set search_path = pg_catalog, public
as $$
begin
    if new.status = 'active' and (tg_op = 'INSERT' or old.status is distinct from 'active') then
        update public.password_reset_tokens
           set used_at = now()
         where user_id = new.user_id and used_at is null;
    end if;
    return new;
end
$$;
revoke execute on function crm_void_reset_links_on_membership() from public;
-- Only callable as a trigger; granted like every definer function (test_tenancy_schema).
grant execute on function crm_void_reset_links_on_membership() to crm_app;

create trigger memberships_void_reset_links
    after insert or update of status on memberships
    for each row execute function crm_void_reset_links_on_membership();
