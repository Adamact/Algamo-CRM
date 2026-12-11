-- The Dubbletter page (#63): likely duplicate pairs across the organization, and pairs
-- the organization has said are not duplicates. Runs as crm_owner.
--
-- NOTE: 0055 is also used by open PRs (#248 issue/60-commit, #251 issue/66-saved-
-- mappings); whichever merges later renumbers its migration.

-- pg_trgm is enabled by #42 already; a no-op safety line.
create extension if not exists pg_trgm;

-- Contacts' name key, the SQL twin of crm.normalize.names.person_name_key (#53): lower
-- case, accents removed, every run of other characters than letters and digits a space.
-- 'Åsa  Öberg-Lind' -> 'asa oberg lind'. A parity test compares the two over shared
-- vectors.
create function f_normalize_person_name(first_name text, last_name text) returns text
language sql immutable parallel safe
set search_path = pg_catalog, public
as $$
    select btrim(regexp_replace(
        regexp_replace(
            public.f_unaccent(lower(coalesce(first_name, '') || ' ' || coalesce(last_name, ''))),
            '[^[:alnum:]]+', ' ', 'g'
        ),
        ' +', ' ', 'g'
    ))
$$;

grant execute on function f_normalize_person_name(text, text) to crm_app;

-- "Liknande namn" for contacts, like company_name_keys (0033): the trigram operator is not
-- leakproof, so under RLS no trigram index could be used on people. A narrow lookup table
-- the app role may only read, kept in step by a trigger, is searched by a security
-- definer function for the caller's own organization only.
create table person_name_keys (
    person_id uuid primary key,
    organization_id uuid not null references organizations (id) on delete restrict,
    name_key text not null
);
create index person_name_keys_organization_idx on person_name_keys (organization_id);
create index person_name_keys_name_trgm_idx on person_name_keys using gin (name_key gin_trgm_ops);
revoke all on person_name_keys from crm_app;
grant select on person_name_keys to crm_app;

-- Backfill before row-level security is on (the owner is bound by FORCE on people).
alter table people no force row level security;
insert into person_name_keys (person_id, organization_id, name_key)
select id, organization_id, f_normalize_person_name(first_name, last_name) from people;
alter table people force row level security;

select crm_enable_org_rls('person_name_keys');
create policy person_name_keys_definer_read on person_name_keys for select to crm_owner
    using (true);

create function crm_sync_person_name_key() returns trigger
language plpgsql security definer
set search_path = pg_catalog, public
as $$
begin
    if tg_op = 'DELETE' then
        delete from public.person_name_keys where person_id = old.id;
        return old;
    end if;
    insert into public.person_name_keys (person_id, organization_id, name_key)
    values (new.id, new.organization_id,
            public.f_normalize_person_name(new.first_name, new.last_name))
    on conflict (person_id) do update set name_key = excluded.name_key;
    return new;
end
$$;
revoke execute on function crm_sync_person_name_key() from public;
-- Only callable as a trigger; granted like every definer function (test_tenancy_schema).
grant execute on function crm_sync_person_name_key() to crm_app;

create trigger people_sync_name_key after insert or update of first_name, last_name on people
    for each row execute function crm_sync_person_name_key();
create trigger people_drop_name_key after delete on people
    for each row execute function crm_sync_person_name_key();

-- Pairs of live records in the caller's organization whose name keys are alike
-- (similarity >= p_threshold), the most alike first: a < b, at most p_limit (5 000).
-- Reads the organization from crm_current_org_id(), never a parameter; the records' own
-- tables are read under their row-level security, so deleted and merged ones drop out.
create function crm_duplicate_name_pairs(p_entity text, p_threshold real, p_limit int)
returns table (a uuid, b uuid, score real)
language plpgsql stable security definer
set search_path = pg_catalog, public
set enable_seqscan = off
as $$
declare
    org text := public.crm_current_org_id()::text;
begin
    if org is null then
        return;
    end if;
    perform set_config('pg_trgm.similarity_threshold', greatest(p_threshold, 0.3)::text, true);
    if p_entity = 'company' then
        return query
            select x.company_id, y.company_id, public.similarity(x.name_key, y.name_key)
            from public.company_name_keys x
            join public.company_name_keys y
                on y.organization_id::text = org
                and y.name_key operator(public.%) x.name_key
                and y.company_id > x.company_id
            join public.companies cx on cx.id = x.company_id
                and cx.deleted_at is null and cx.merged_into_id is null
            join public.companies cy on cy.id = y.company_id
                and cy.deleted_at is null and cy.merged_into_id is null
            where x.organization_id::text = org and x.name_key <> ''
            order by 3 desc, 1, 2
            limit greatest(least(p_limit, 5000), 0);
    elsif p_entity = 'person' then
        return query
            select x.person_id, y.person_id, public.similarity(x.name_key, y.name_key)
            from public.person_name_keys x
            join public.person_name_keys y
                on y.organization_id::text = org
                and y.name_key operator(public.%) x.name_key
                and y.person_id > x.person_id
            join public.people px on px.id = x.person_id
                and px.deleted_at is null and px.merged_into_id is null
            join public.people py on py.id = y.person_id
                and py.deleted_at is null and py.merged_into_id is null
            where x.organization_id::text = org and x.name_key <> ''
            order by 3 desc, 1, 2
            limit greatest(least(p_limit, 5000), 0);
    end if;
end
$$;

revoke execute on function crm_duplicate_name_pairs(text, real, int) from public;
grant execute on function crm_duplicate_name_pairs(text, real, int) to crm_app;

-- "Inte dubbletter": a pair the organization has looked at and kept apart. Never deleted:
-- "Ångra" sets revoked_at, so the dismissal itself stays traceable.
create table duplicate_dismissals (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references organizations (id) on delete restrict,
    entity_type text not null
        constraint duplicate_dismissals_entity_type check (entity_type in ('company', 'person')),
    record_a_id uuid not null,
    record_b_id uuid not null,
    dismissed_by_user_id uuid references users (id),
    dismissed_at timestamptz not null default now(),
    revoked_at timestamptz,
    revoked_by_user_id uuid references users (id),
    created_at timestamptz not null default now(),
    created_by_user_id uuid references users (id),
    updated_at timestamptz not null default now(),
    updated_by_user_id uuid references users (id),
    constraint duplicate_dismissals_ordered check (record_a_id < record_b_id),
    constraint duplicate_dismissals_organization_id_id_key unique (organization_id, id)
);

create unique index duplicate_dismissals_active_key
    on duplicate_dismissals (organization_id, entity_type, record_a_id, record_b_id)
    where revoked_at is null;
create index duplicate_dismissals_organization_idx
    on duplicate_dismissals (organization_id, entity_type, dismissed_at desc);

create trigger duplicate_dismissals_set_updated_at before update on duplicate_dismissals
    for each row execute function set_updated_at();

select crm_enable_org_rls('duplicate_dismissals');
select crm_track_history('duplicate_dismissals', 'duplicate_dismissal');
