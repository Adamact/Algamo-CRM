-- Contactability (#112): "Kontakta inte" can be overridden for one draft with a reason,
-- and an organization admin can lift a GDPR suppression when the person comes back of
-- their own accord. Runs as crm_owner.

-- Why a draft was prepared for someone who objected ("Svar på personens egen fråga").
-- Shown on the draft in the timeline; the audit log has `privacy.dnc_override`.
alter table email_drafts add column dnc_override_reason text
    constraint email_drafts_dnc_override_reason_length
        check (dnc_override_reason is null or length(dnc_override_reason) between 1 and 500);

-- crm_app has no DELETE on gdpr_suppressions (0042). Lifting one goes through this
-- function only, for the caller's own organization; the API requires an admin and a
-- reason, and writes `gdpr.suppression_removed`. Returns whether a row was removed.
create function crm_remove_gdpr_suppression(p_hash text) returns boolean
language plpgsql security definer
set search_path = pg_catalog, public
as $$
declare
    org uuid := crm_current_org_id();
    removed int;
begin
    if org is null then
        raise exception 'suppression: no organization in this transaction'
            using errcode = 'insufficient_privilege';
    end if;
    delete from public.gdpr_suppressions where organization_id = org and email_hash = p_hash;
    get diagnostics removed = row_count;
    return removed > 0;
end
$$;

revoke execute on function crm_remove_gdpr_suppression(text) from public;
grant execute on function crm_remove_gdpr_suppression(text) to crm_app;
