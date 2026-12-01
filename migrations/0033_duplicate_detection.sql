-- Duplicate detection (#42). Runs as crm_owner. The Python mirror of the name
-- normalization is crm.domain.company_name; both must agree (tested name by name).

-- Lowercase and unaccent; every run of other characters than a-z/0-9 becomes a space; the
-- legal suffixes and noise words go; whitespace is collapsed:
--   'Exempel-Bygg i Sverige AB' -> 'exempel bygg', 'Åkesson Trä AB' -> 'akesson tra'
create function f_normalize_company_name(text) returns text
language sql immutable parallel safe strict
set search_path = pg_catalog, public
as $$
    select btrim(regexp_replace(
        regexp_replace(
            regexp_replace(
                ' ' || regexp_replace(public.f_unaccent(lower($1)), '[^a-z0-9]+', ' ', 'g') || ' ',
                '\m(i +sverige|ek +for|ekonomisk +forening)\M', ' ', 'g'
            ),
            '\m(ab|aktiebolag|publ|hb|kb|handelsbolag|sverige|sweden|group|koncern)\M', ' ', 'g'
        ),
        ' +', ' ', 'g'
    ))
$$;

grant execute on function f_normalize_company_name(text) to crm_app;

-- People: the name expression is the one of people_name_search_idx (0019), which also
-- serves equality; mobile and phone numbers are stored in E.164.
create index people_organization_mobile_idx on people (organization_id, mobile_phone)
    where mobile_phone is not null;
create index people_organization_phone_idx on people (organization_id, phone)
    where phone is not null;

-- "Liknande namn". The trigram operator `%` is not leakproof, so under the app role's
-- row-level security Postgres cannot use a trigram index for it and evaluates every
-- company (~350 ms at 10 000 companies). The normalized names therefore live in a narrow
-- lookup table the app role may only read (under RLS): a trigger keeps it in step with
-- `companies`, and `crm_company_name_candidates()` (security definer) reads it for the
-- caller's own organization only (crm_current_org_id(), never a parameter), returning ids
-- and scores. The owner's select policy on this table alone lets the index be used.
create table company_name_keys (
    company_id uuid primary key,
    organization_id uuid not null references organizations (id) on delete restrict,
    name_key text not null
);
create index company_name_keys_organization_idx on company_name_keys (organization_id);
create index company_name_keys_name_trgm_idx on company_name_keys using gin (name_key gin_trgm_ops);
revoke all on company_name_keys from crm_app;
grant select on company_name_keys to crm_app;

-- Backfill before row-level security is on (the owner is bound by FORCE on companies).
alter table companies no force row level security;
insert into company_name_keys (company_id, organization_id, name_key)
select id, organization_id, f_normalize_company_name(name) from companies;
alter table companies force row level security;

select crm_enable_org_rls('company_name_keys');
create policy company_name_keys_definer_read on company_name_keys for select to crm_owner
    using (true);

create function crm_sync_company_name_key() returns trigger
language plpgsql security definer
set search_path = pg_catalog, public
as $$
begin
    if tg_op = 'DELETE' then
        delete from public.company_name_keys where company_id = old.id;
        return old;
    end if;
    insert into public.company_name_keys (company_id, organization_id, name_key)
    values (new.id, new.organization_id, public.f_normalize_company_name(new.name))
    on conflict (company_id) do update set name_key = excluded.name_key;
    return new;
end
$$;
revoke execute on function crm_sync_company_name_key() from public;
-- Only callable as a trigger; granted like every definer function (test_tenancy_schema).
grant execute on function crm_sync_company_name_key() to crm_app;

create trigger companies_sync_name_key after insert or update of name on companies
    for each row execute function crm_sync_company_name_key();
create trigger companies_drop_name_key after delete on companies
    for each row execute function crm_sync_company_name_key();

-- The planner's default estimate for `%` (1 % of the rows) makes a scan of the narrow
-- table, or of the organization_id index, look cheaper than the trigram index; it is not
-- (~90 ms at 10 000 rows against <1 ms). So this lookup never scans, and compares the
-- organization as text, which only the trigram index can then serve.
create function crm_company_name_candidates(p_name text, p_threshold real, p_limit int)
returns table (id uuid, score real)
language plpgsql stable security definer
set search_path = pg_catalog, public
set enable_seqscan = off
as $$
begin
    if public.crm_current_org_id() is null or coalesce(p_name, '') = '' then
        return;
    end if;
    perform set_config('pg_trgm.similarity_threshold', greatest(p_threshold, 0.3)::text, true);
    return query
        select k.company_id, public.similarity(k.name_key, p_name)
        from public.company_name_keys k
        where k.organization_id::text = public.crm_current_org_id()::text
          and k.name_key operator(public.%) p_name
        order by 2 desc, k.company_id
        limit greatest(least(p_limit, 50), 0);
end
$$;

revoke execute on function crm_company_name_candidates(text, real, int) from public;
grant execute on function crm_company_name_candidates(text, real, int) to crm_app;
