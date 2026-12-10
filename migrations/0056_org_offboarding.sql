-- Offboarding an organization (#118): a grace period, then a verified hard deletion of
-- every row it owns. Runs as crm_owner. Docs: docs/runbooks/offboard-organization.md.
--
-- The one sanctioned way to delete an organization: crm_purge_org_batch and
-- crm_purge_org_finish below, SECURITY DEFINER functions owned by crm_owner. They set the
-- transaction-local flags the append-only and no-hard-delete triggers of #18/#19 accept
-- only from crm_owner (crm.erasure, crm.redaction), and refuse to touch any organization
-- that is not in `offboarding` past its date. crm_app still cannot delete directly.

-- 1. The organization's state. Both columns are in its field history (organizations is
-- history-tracked since 0006), so starting and cancelling are recorded there too.
alter table organizations
    add column status text not null default 'active'
        constraint organizations_status check (status in ('active', 'offboarding')),
    add column offboarding_started_at timestamptz,
    add column offboarding_scheduled_at timestamptz,
    add constraint organizations_offboarding check (
        (status = 'active' and offboarding_scheduled_at is null
            and offboarding_started_at is null)
        or (status = 'offboarding' and offboarding_scheduled_at is not null
            and offboarding_started_at is not null)
    );

-- 2. The tombstone: what remains after the purge. A platform table without
-- organization_id (the org is `purged_org_id`, so the zero-rows scan stays meaningful) and
-- without personal data: ids, a hash of the name, dates, the operator's label and counts.
create table org_offboarding_log (
    id uuid primary key default gen_random_uuid(),
    purged_org_id uuid not null,
    -- SHA-256 (hex) of the organization's name, so the certificate can be matched to the
    -- controller without keeping the name.
    org_name_sha256 text not null
        constraint org_offboarding_log_name_hash check (org_name_sha256 ~ '^[0-9a-f]{64}$'),
    started_at timestamptz not null,
    scheduled_at timestamptz not null,
    -- The operator who ran crm org-offboard (a label such as an OS account, not a name).
    operator text not null
        constraint org_offboarding_log_operator_length check (char_length(operator) between 1 and 100),
    -- An organization export (#64) within 30 days, or the operator's waiver.
    export_at timestamptz,
    waiver boolean not null default false,
    cancelled_at timestamptz,
    journaled_at timestamptz,
    purged_at timestamptz,
    -- Rows deleted per table: {"companies": 120, ...}.
    counts jsonb not null default '{}',
    constraint org_offboarding_log_export_or_waiver check (export_at is not null or waiver)
);
create index org_offboarding_log_org_idx on org_offboarding_log (purged_org_id, started_at desc);
-- The app writes it (the CLI and the purge job); nothing deletes it.
revoke delete, truncate on org_offboarding_log from crm_app;

-- 3. Delete permission for the purge only. Every org-scoped table with row-level
-- security gets a policy that lets crm_owner delete the rows of the organization named in
-- crm.org_purge, which only the purge functions set. Tables created later get it from
-- crm_enable_org_rls; a schema test checks every org-scoped table has it.
create function crm_add_org_purge_policy(tbl regclass) returns void
language plpgsql
set search_path = pg_catalog, public
as $$
begin
    execute format('drop policy if exists org_purge on %s', tbl);
    execute format(
        'create policy org_purge on %s for delete to crm_owner '
        'using (organization_id = nullif(current_setting(''crm.org_purge'', true), '''')::uuid)',
        tbl
    );
end
$$;

do $$
declare
    r record;
begin
    for r in
        select c.oid::regclass as tbl
        from pg_class c
        join pg_namespace n on n.oid = c.relnamespace and n.nspname = 'public'
        where c.relkind = 'r' and c.relrowsecurity
          and exists (
              select 1 from pg_attribute a
              where a.attrelid = c.oid and a.attname = 'organization_id' and not a.attisdropped
          )
    loop
        perform crm_add_org_purge_policy(r.tbl);
    end loop;
end
$$;

create or replace function crm_enable_org_rls(tbl regclass) returns void
language plpgsql
set search_path = pg_catalog, public
as $$
begin
    execute format('alter table %s enable row level security', tbl);
    execute format('alter table %s force row level security', tbl);
    execute format('drop policy if exists org_isolation on %s', tbl);
    execute format(
        'create policy org_isolation on %s for all '
        'using (organization_id = crm_current_org_id()) '
        'with check (organization_id = crm_current_org_id())',
        tbl
    );
    -- Offboarding (#118): only the purge functions set crm.org_purge.
    perform crm_add_org_purge_policy(tbl);
end
$$;

create policy organizations_purge on organizations for delete to crm_owner
    using (id = nullif(current_setting('crm.org_purge', true), '')::uuid);

-- 4. Which organizations are due, and in which order their tables empty.
create function crm_org_purge_due(p_now timestamptz) returns setof uuid
language sql stable security definer
set search_path = pg_catalog, public
as $$
    select o.id from public.organizations o
    where o.status = 'offboarding' and o.offboarding_scheduled_at <= p_now
    order by o.offboarding_scheduled_at, o.id
$$;
revoke all on function crm_org_purge_due(timestamptz) from public;
grant execute on function crm_org_purge_due(timestamptz) to crm_app;

-- Every table with organization_id, and the foreign keys between them that block a
-- delete (NO ACTION or RESTRICT; SET NULL and CASCADE do not). crm.orgs.offboarding
-- deletes referencing tables before the tables they reference.
create function crm_org_purge_plan()
returns table (table_name text, depends_on text)
language sql stable security definer
set search_path = pg_catalog, public
as $$
    with org_tables as (
        select c.oid, c.relname::text as name
        from pg_class c
        join pg_namespace n on n.oid = c.relnamespace and n.nspname = 'public'
        where c.relkind = 'r'
          and exists (
              select 1 from pg_attribute a
              where a.attrelid = c.oid and a.attname = 'organization_id' and not a.attisdropped
          )
    )
    select t.name, null::text from org_tables t
    union all
    select child.name, parent.name
    from pg_constraint k
    join org_tables child on child.oid = k.conrelid
    join org_tables parent on parent.oid = k.confrelid
    where k.contype = 'f' and k.confdeltype in ('a', 'r') and k.conrelid <> k.confrelid
$$;
revoke all on function crm_org_purge_plan() from public;
grant execute on function crm_org_purge_plan() to crm_app;

create function crm_org_purge_check(p_org uuid) returns void
language plpgsql stable security definer
set search_path = pg_catalog, public
as $$
begin
    if not exists (
        select 1 from public.organizations o
        where o.id = p_org and o.status = 'offboarding' and o.offboarding_scheduled_at <= now()
    ) then
        raise exception 'org purge: % is not offboarding past its date', p_org
            using errcode = 'insufficient_privilege';
    end if;
end
$$;
revoke all on function crm_org_purge_check(uuid) from public;
-- Harmless for crm_app (it only raises), and every definer function is callable by it.
grant execute on function crm_org_purge_check(uuid) to crm_app;

-- 5. Delete up to p_limit rows of one table for the organization. Rows that another row
-- of the same table still points at (merged_into_id) wait for a later batch. Returns how
-- many were deleted; 0 means the table is empty for the organization.
create function crm_purge_org_batch(p_org uuid, p_table regclass, p_limit int) returns int
language plpgsql security definer
set search_path = pg_catalog, public
as $$
declare
    tbl_name text;
    self_ref text := '';
    col text;
    deleted int;
begin
    perform crm_org_purge_check(p_org);
    select c.relname into tbl_name from pg_class c
    where c.oid = p_table and c.relnamespace = 'public'::regnamespace and c.relkind = 'r';
    if tbl_name is null or not exists (
        select 1 from pg_attribute a
        where a.attrelid = p_table and a.attname = 'organization_id' and not a.attisdropped
    ) then
        raise exception 'org purge: % is not an organization-scoped table', p_table
            using errcode = 'insufficient_privilege';
    end if;
    for col in
        select a.attname from pg_constraint k
        join pg_attribute a on a.attrelid = k.conrelid and a.attnum = any(k.conkey)
        where k.contype = 'f' and k.conrelid = p_table and k.confrelid = p_table
          and a.attname <> 'organization_id'
    loop
        self_ref := self_ref || format(
            ' and not exists (select 1 from %s r where r.organization_id = t.organization_id'
            ' and r.%I = t.id)',
            p_table, col
        );
    end loop;
    -- The organization's context: RLS, and the history trigger for rows that a SET NULL
    -- foreign key updates on the way (those history rows go when record_events does).
    perform set_config('app.org_id', p_org::text, true);
    perform set_config('app.user_id', '', true);
    perform set_config('app.actor_type', 'system', true);
    perform set_config('app.source', 'system', true);
    perform set_config('crm.org_purge', p_org::text, true);
    perform set_config('crm.erasure', 'on', true);
    perform set_config('crm.redaction', 'on', true);
    execute format(
        'delete from %s where ctid = any(array('
        'select t.ctid from %s t where t.organization_id = $1%s limit $2))',
        p_table, p_table, self_ref
    ) using p_org, p_limit;
    get diagnostics deleted = row_count;
    perform set_config('crm.erasure', 'off', true);
    perform set_config('crm.redaction', 'off', true);
    perform set_config('crm.org_purge', '', true);
    return deleted;
end
$$;
revoke all on function crm_purge_org_batch(uuid, regclass, int) from public;
grant execute on function crm_purge_org_batch(uuid, regclass, int) to crm_app;

-- 6. The last step: verify that no table holds a row of the organization, then delete the
-- organization itself. Raises (and deletes nothing) if any row remains.
create function crm_purge_org_finish(p_org uuid) returns void
language plpgsql security definer
set search_path = pg_catalog, public
as $$
declare
    r record;
    remaining bigint;
begin
    perform crm_org_purge_check(p_org);
    perform set_config('app.org_id', p_org::text, true);
    for r in
        select c.oid::regclass as tbl
        from pg_class c
        join pg_namespace n on n.oid = c.relnamespace and n.nspname = 'public'
        where c.relkind = 'r'
          and exists (
              select 1 from pg_attribute a
              where a.attrelid = c.oid and a.attname = 'organization_id' and not a.attisdropped
          )
    loop
        execute format('select count(*) from %s where organization_id = $1', r.tbl)
            into remaining using p_org;
        if remaining > 0 then
            raise exception 'org purge: % still has % row(s) of %', r.tbl, remaining, p_org;
        end if;
    end loop;
    update public.users set last_active_organization_id = null
    where last_active_organization_id = p_org;
    perform set_config('app.user_id', '', true);
    perform set_config('app.actor_type', 'system', true);
    perform set_config('app.source', 'system', true);
    perform set_config('crm.org_purge', p_org::text, true);
    perform set_config('crm.erasure', 'on', true);
    delete from public.organizations where id = p_org;
    perform set_config('crm.erasure', 'off', true);
    perform set_config('crm.org_purge', '', true);
end
$$;
revoke all on function crm_purge_org_finish(uuid) from public;
grant execute on function crm_purge_org_finish(uuid) to crm_app;
