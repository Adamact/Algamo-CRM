-- Recomputing follow-up due dates after the calendar or the rules change (#88). Runs as
-- crm_owner.

-- "Ja, räkna om" flags the open follow-ups with needs_recompute and one shared batch id;
-- the due-date job moves them. The column is in the field history, so every moved row's
-- history carries the batch.
alter table follow_ups add column recompute_batch_id uuid;

create index follow_ups_needs_recompute_idx on follow_ups (organization_id)
    where needs_recompute and status = 'open' and deleted_at is null;

-- The due-date job runs per organization (one transaction each, app.org_id set). Without
-- an organization the app role sees none, so this definer function lists them: ids only,
-- read from organizations alone (organizations_select_by_owner, 0004).
create function crm_follow_up_job_orgs() returns setof uuid
language sql stable security definer
set search_path = pg_catalog, public
as $$
    select o.id from public.organizations o where o.archived_at is null order by o.id
$$;
revoke all on function crm_follow_up_job_orgs() from public;
grant execute on function crm_follow_up_job_orgs() to crm_app;
