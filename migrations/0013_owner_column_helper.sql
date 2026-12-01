-- The record owner (Ansvarig) convention (#30). Runs as crm_owner.

-- Add an owner (or assignee) column to an org-scoped table, in the migration that creates
-- the table:
--   select crm_add_owner_column('companies');                       -- owner_user_id
--   select crm_add_owner_column('follow_ups', 'assignee_user_id');
-- The composite foreign key to memberships (organization_id, user_id) makes an owner from
-- another organization impossible at database level; a null owner skips the check
-- (MATCH SIMPLE). Memberships are never hard-deleted, so the key stays valid after a
-- member is deactivated.
create function crm_add_owner_column(tbl regclass, col text default 'owner_user_id')
returns void
language plpgsql
set search_path = pg_catalog, public
as $$
declare
    rel text := (select relname from pg_class where oid = tbl);
begin
    execute format('alter table %s add column %I uuid', tbl, col);
    execute format(
        'alter table %s add constraint %I foreign key (organization_id, %I) '
        'references memberships (organization_id, user_id)',
        tbl, rel || '_' || col || '_fkey', col
    );
    execute format(
        'create index %I on %s (organization_id, %I)', rel || '_' || col || '_idx', tbl, col
    );
end
$$;
