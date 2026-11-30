-- Member management helpers (#26). Runs as crm_owner.

-- How many active memberships a user has across all organizations. Deactivating someone
-- in one organization revokes their sessions only when this reaches 0. RLS hides the
-- other organizations' memberships from crm_app, so it asks through this function, which
-- reveals only a number.
--
-- FORCE binds the owner to the memberships policies too; their "own memberships" rule
-- (user_id = crm_current_user_id()) is used by pointing app.user_id at the user for the
-- duration of the query and restoring the caller's value afterwards.
create function crm_active_membership_count(p_user_id uuid) returns int
language plpgsql security definer
set search_path = pg_catalog, public
as $$
declare
    caller text := current_setting('app.user_id', true);
    result int;
begin
    perform set_config('app.user_id', p_user_id::text, true);
    select count(*)::int into result
    from public.memberships m
    join public.organizations o on o.id = m.organization_id
    where m.user_id = p_user_id and m.status = 'active' and o.archived_at is null;
    perform set_config('app.user_id', coalesce(caller, ''), true);
    return result;
end
$$;

revoke execute on function crm_active_membership_count(uuid) from public;
grant execute on function crm_active_membership_count(uuid) to crm_app;
