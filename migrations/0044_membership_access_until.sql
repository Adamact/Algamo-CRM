-- Membership end dates (#32). Runs as crm_owner.
-- "Åtkomst till och med": the last day the member has access. The hourly job
-- membership_expiry deactivates the membership once the organization's local date has
-- passed it (crm.tenant.members.deactivate_expired). The column is covered by the
-- memberships history trigger (0006), so every change is in the field history.

alter table memberships add column access_until date;

create index memberships_access_until_idx on memberships (organization_id, access_until)
    where status = 'active' and access_until is not null;

-- The job runs per organization (one transaction each, app.org_id set), comparing with
-- the organization's own local date. Without an organization the app role sees none, so
-- this definer function lists them: ids only, read from organizations alone
-- (organizations_select_by_owner, 0004). Memberships stay behind their policy.
create function crm_membership_expiry_orgs() returns setof uuid
language sql stable security definer
set search_path = pg_catalog, public
as $$
    select o.id from public.organizations o where o.archived_at is null order by o.id
$$;
revoke all on function crm_membership_expiry_orgs() from public;
grant execute on function crm_membership_expiry_orgs() to crm_app;
