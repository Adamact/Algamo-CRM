-- Creating organizations (#28): crm_app has no insert policy on organizations, so the
-- platform admin's form and `crm org-create` create them through this definer function.
-- The caller's transaction already has app.org_id set to the new organization's id
-- (org_creation.py picks the id first), so the history trigger writes the "created" event
-- into that organization and the rest of the creation (owner membership or invitation,
-- template hooks, audit row) runs in the same transaction. Runs as crm_owner.

create function crm_create_organization(
    p_id uuid,
    p_name text,
    p_slug text,
    p_kind text,
    p_locale text,
    p_template text,
    p_created_by uuid
) returns void
language plpgsql security definer
set search_path = pg_catalog, public
as $$
begin
    if p_id is null or p_id is distinct from crm_current_org_id() then
        raise exception 'create organization: the transaction is not scoped to the new id'
            using errcode = 'insufficient_privilege';
    end if;
    if p_template not in ('sales_b2b', 'sponsorship', 'empty') then
        raise exception 'create organization: unknown template %', p_template
            using errcode = 'check_violation';
    end if;
    insert into public.organizations
        (id, name, slug, kind, default_locale, settings, created_by_user_id, updated_by_user_id)
    values
        (p_id, p_name, p_slug, p_kind, p_locale,
         jsonb_build_object('general', jsonb_build_object('template', p_template)),
         p_created_by, p_created_by);
end
$$;

revoke execute on function crm_create_organization(uuid, text, text, text, text, text, uuid)
    from public;
grant execute on function crm_create_organization(uuid, text, text, text, text, text, uuid)
    to crm_app;

-- The platform admin's organization list: names and active member counts only, never
-- record data. RLS hides other organizations' memberships even from the owner, so the
-- count scopes the transaction to each organization in turn and restores the caller's
-- setting afterwards.
create function crm_admin_list_organizations()
returns table (
    id uuid,
    name text,
    slug text,
    kind text,
    default_locale text,
    created_at timestamptz,
    archived_at timestamptz,
    active_members bigint
)
language plpgsql security definer
set search_path = pg_catalog, public
as $$
declare
    previous text := current_setting('app.org_id', true);
    org record;
begin
    for org in
        select o.id, o.name, o.slug, o.kind, o.default_locale, o.created_at, o.archived_at
        from public.organizations o
        order by o.created_at, o.id
    loop
        perform set_config('app.org_id', org.id::text, true);
        id := org.id;
        name := org.name;
        slug := org.slug;
        kind := org.kind;
        default_locale := org.default_locale;
        created_at := org.created_at;
        archived_at := org.archived_at;
        select count(*) into active_members
        from public.memberships m
        where m.organization_id = org.id and m.status = 'active';
        return next;
    end loop;
    perform set_config('app.org_id', coalesce(previous, ''), true);
end
$$;

revoke execute on function crm_admin_list_organizations() from public;
grant execute on function crm_admin_list_organizations() to crm_app;
