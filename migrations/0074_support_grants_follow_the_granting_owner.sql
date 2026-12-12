-- Support access (#33), security review 2026-12-12. Runs as crm_owner.
--
-- 1. A grant is valid only while the owner who gave it is still an active owner of the
--    organization, with an active account: demoting, deactivating or removing that owner
--    ends the platform admin's access at the next request. (Offboarding, which ends every
--    membership, keeps the grant: the organization stays readable for its 30 days.)
-- 2. The definer functions answer only for the caller's own user (app.user_id, set by
--    user_tx): any other SQL running as crm_app cannot ask about another user's grants.

-- Whether p_owner is still an active owner of p_org with an active account. The memberships
-- policy shows a user's own rows in every organization, so it looks as that user for the
-- query and restores the caller's app.user_id (as crm_active_membership_count does). Not a
-- definer function itself: only the two definer functions below call it, so it runs as
-- crm_owner there, and crm_app cannot execute it.
create function crm_support_granter_is_owner(p_org uuid, p_owner uuid) returns boolean
language plpgsql
set search_path = pg_catalog, public
as $$
declare
    caller text := current_setting('app.user_id', true);
    result boolean;
begin
    perform set_config('app.user_id', p_owner::text, true);
    -- Offboarding (#118) ends every membership as the system but keeps the organization
    -- open for reading for 30 days, support included: an owner ended that way still counts.
    select exists (
        select 1 from public.memberships m
        join public.users u on u.id = m.user_id and u.is_active
        join public.organizations o on o.id = m.organization_id
        where m.organization_id = p_org and m.user_id = p_owner and m.role = 'owner'
          and (m.status = 'active'
               or (o.status = 'offboarding' and m.deactivated_by_user_id is null))
    ) into result;
    perform set_config('app.user_id', coalesce(caller, ''), true);
    return result;
end
$$;
revoke all on function crm_support_granter_is_owner(uuid, uuid) from public;

create or replace function crm_support_access(p_user_id uuid, p_slug text, p_now timestamptz)
returns table (
    id uuid, name text, slug text, kind text, default_locale text, time_zone text,
    currency text, accent_color text, org_status text, offboarding_scheduled_at timestamptz,
    grant_id uuid, level text, expires_at timestamptz, session_started_at timestamptz
)
language sql volatile security definer
set search_path = pg_catalog, public
as $$
    select o.id, o.name::text, o.slug, o.kind, o.default_locale, o.time_zone,
           o.currency::text, o.accent_color, o.status, o.offboarding_scheduled_at,
           g.id, g.level, g.expires_at, g.session_started_at
    from public.organizations o
    join public.support_access_grants g on g.organization_id = o.id
    where o.slug = p_slug and o.archived_at is null
      and p_user_id = public.crm_current_user_id()
      and g.granted_to_user_id = p_user_id
      and g.revoked_at is null and g.starts_at <= p_now and g.expires_at > p_now
      and public.crm_support_granter_is_owner(g.organization_id, g.granted_by_user_id)
    order by g.expires_at desc
    limit 1
$$;
revoke all on function crm_support_access(uuid, text, timestamptz) from public;
grant execute on function crm_support_access(uuid, text, timestamptz) to crm_app;

create or replace function crm_support_orgs(p_user_id uuid, p_now timestamptz)
returns table (id uuid, name text, slug text, level text, expires_at timestamptz)
language sql volatile security definer
set search_path = pg_catalog, public
as $$
    select distinct on (o.id) o.id, o.name::text, o.slug, g.level, g.expires_at
    from public.organizations o
    join public.support_access_grants g on g.organization_id = o.id
    where o.archived_at is null
      and p_user_id = public.crm_current_user_id()
      and g.granted_to_user_id = p_user_id
      and g.revoked_at is null and g.starts_at <= p_now and g.expires_at > p_now
      and public.crm_support_granter_is_owner(g.organization_id, g.granted_by_user_id)
    order by o.id, g.expires_at desc
$$;
revoke all on function crm_support_orgs(uuid, timestamptz) from public;
grant execute on function crm_support_orgs(uuid, timestamptz) to crm_app;
