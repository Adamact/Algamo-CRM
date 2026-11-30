-- Baseline: extensions, Swedish collation, shared trigger function and the default
-- privileges that give the runtime role (crm_app) access to every table crm_owner creates.
-- Runs as crm_owner (see docs/database.md).

-- Trigram and accent-insensitive search (Kunder search).
create extension if not exists pg_trgm;
create extension if not exists unaccent;

-- Swedish sort order (Å, Ä, Ö after Z) for name columns: COLLATE "sv-SE-x-icu".
-- Postgres built with ICU (Debian/Ubuntu packages, the official image) ships it; create it
-- if it is missing, and fail loudly if ICU is not available at all.
do $$
begin
    if not exists (select 1 from pg_collation where collname = 'sv-SE-x-icu') then
        begin
            create collation "sv-SE-x-icu" (provider = icu, locale = 'sv-SE');
        exception when others then
            raise exception 'collation "sv-SE-x-icu" is missing and could not be created: '
                'this Postgres must be built with ICU support (%)', sqlerrm;
        end;
    end if;
end
$$;

-- Keeps updated_at current; attached to every table that has the column:
--   create trigger <table>_set_updated_at before update on <table>
--       for each row execute function set_updated_at();
create or replace function set_updated_at() returns trigger
language plpgsql as $$
begin
    new.updated_at := now();
    return new;
end
$$;

-- Every table and sequence crm_owner creates from now on is usable by crm_app.
alter default privileges for role crm_owner in schema public
    grant select, insert, update, delete on tables to crm_app;
alter default privileges for role crm_owner in schema public
    grant usage, select on sequences to crm_app;
