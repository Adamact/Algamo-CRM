-- User management for the platform admin and org admins.
--
-- 1. crm_admin_list_memberships(): every membership with its organization's name and
--    slug, for the platform admin's user list. RLS hides other organizations'
--    memberships even from crm_owner (FORCE), so like crm_admin_list_organizations (0012)
--    it scopes the transaction to each organization in turn and restores the caller's
--    setting afterwards. Names, roles and statuses only: never record data.
-- 2. crm_user_other_org_count(user_id): how many organizations other than the current one
--    the user has a membership in (any status). An org admin may only make a password
--    reset link for a user who belongs to their organization alone; otherwise an admin of
--    one organization could take over an account that also opens another one.

create function crm_admin_list_memberships()
returns table (
    user_id uuid,
    organization_id uuid,
    organization_name text,
    organization_slug text,
    role text,
    status text
)
language plpgsql security definer
set search_path = pg_catalog, public
as $$
declare
    previous text := current_setting('app.org_id', true);
    org record;
begin
    for org in
        select o.id, o.name, o.slug from public.organizations o order by o.name, o.id
    loop
        perform set_config('app.org_id', org.id::text, true);
        return query
            select m.user_id, org.id, org.name, org.slug, m.role, m.status
            from public.memberships m
            where m.organization_id = org.id;
    end loop;
    perform set_config('app.org_id', coalesce(previous, ''), true);
end
$$;

revoke execute on function crm_admin_list_memberships() from public;
grant execute on function crm_admin_list_memberships() to crm_app;

create function crm_user_other_org_count(p_user_id uuid)
returns bigint
language plpgsql security definer
set search_path = pg_catalog, public
as $$
declare
    current_org uuid := crm_current_org_id();
    previous_user text := current_setting('app.user_id', true);
    result bigint;
begin
    if current_org is null then
        raise exception 'crm_user_other_org_count needs an organization context'
            using errcode = 'insufficient_privilege';
    end if;
    -- The memberships policy shows a user's own rows in every organization.
    perform set_config('app.user_id', p_user_id::text, true);
    select count(distinct m.organization_id) into result
    from public.memberships m
    where m.user_id = p_user_id and m.organization_id <> current_org;
    perform set_config('app.user_id', coalesce(previous_user, ''), true);
    return result;
end
$$;

revoke execute on function crm_user_other_org_count(uuid) from public;
grant execute on function crm_user_other_org_count(uuid) to crm_app;
