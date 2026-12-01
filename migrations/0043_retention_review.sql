-- Retention review, "Gallring" (#117): contacts with no activity for the organization's
-- retention period are flagged for an admin to keep or erase. The CRM flags; it never
-- deletes on its own (R4). Runs as crm_owner. Docs: docs/security/gdpr.md.

alter table people
    -- When something last happened with the contact (crm.privacy.activity is the one
    -- definition of "activity"). Not a business field: no history, no updated_at bump.
    add column last_activity_at timestamptz,
    -- Set by the nightly retention_scan; cleared by "Behåll" or by new activity.
    add column retention_flagged_at timestamptz,
    add column retention_keep_until date,
    add column retention_keep_reason text
        constraint people_retention_keep_reason_length check (
            length(retention_keep_reason) <= 500
        );

-- Backfill: the latest history entry of the contact, else its creation. A backfill, not a
-- change: no history rows (triggers off) and the owner must see every organization.
alter table people no force row level security;
alter table record_events no force row level security;
alter table people disable trigger user;
update people p
set last_activity_at = greatest(
    p.created_at,
    coalesce(
        (select max(e.occurred_at) from record_events e
         where e.organization_id = p.organization_id and e.entity_type = 'person'
           and e.entity_id = p.id),
        p.created_at
    )
);
alter table people enable trigger user;
alter table record_events force row level security;
alter table people force row level security;

alter table people
    alter column last_activity_at set default now(),
    alter column last_activity_at set not null;

create index people_organization_last_activity_idx
    on people (organization_id, last_activity_at) where deleted_at is null;
create index people_organization_retention_flagged_idx
    on people (organization_id, retention_flagged_at)
    where retention_flagged_at is not null and deleted_at is null;

-- last_activity_at is bookkeeping: it is excluded from field history (the other excluded
-- columns stay as 0038 set them), and touching it alone does not change updated_at, so it
-- never causes a stale-write conflict for a member who is editing the contact.
select crm_track_history(
    'people', 'person', array['last_contacted_at', 'last_reply_at', 'last_activity_at'],
    expand_jsonb => '{custom_fields}'
);
create function crm_people_set_updated_at() returns trigger
language plpgsql
set search_path = pg_catalog, public
as $$
begin
    -- search_vector is generated: it has no value yet in a BEFORE trigger's NEW.
    if (to_jsonb(new) - array['last_activity_at', 'search_vector'])
       is distinct from (to_jsonb(old) - array['last_activity_at', 'search_vector']) then
        new.updated_at := now();
    end if;
    return new;
end
$$;
drop trigger people_set_updated_at on people;
create trigger people_set_updated_at before update on people
    for each row execute function crm_people_set_updated_at();

-- The nightly job runs per organization (one transaction each, app.org_id set). Without
-- an organization the app role sees none, so this definer function lists them: ids only
-- (crm_owner may read every organization: organizations_select_by_owner, 0004).
create function crm_retention_scan_orgs() returns setof uuid
language sql stable security definer
set search_path = pg_catalog, public
as $$
    select o.id from public.organizations o where o.archived_at is null order by o.id
$$;
revoke all on function crm_retention_scan_orgs() from public;
grant execute on function crm_retention_scan_orgs() to crm_app;
