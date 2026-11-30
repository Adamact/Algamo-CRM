-- Read access for the read-only support role and the backup role (#106, #13), in every
-- database migrated after the roles exist. The roles themselves are cluster objects,
-- created by deploy/postgres/hardening.sql (which also grants this in databases that were
-- migrated before it ran). Skipped where the roles do not exist (a fresh local cluster):
-- nothing else depends on these grants.
DO $$
BEGIN
    IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'crm_readonly') THEN
        GRANT USAGE ON SCHEMA public TO crm_readonly;
        GRANT SELECT ON ALL TABLES IN SCHEMA public TO crm_readonly;
        GRANT SELECT ON ALL SEQUENCES IN SCHEMA public TO crm_readonly;
        ALTER DEFAULT PRIVILEGES FOR ROLE crm_owner IN SCHEMA public
            GRANT SELECT ON TABLES TO crm_readonly;
        ALTER DEFAULT PRIVILEGES FOR ROLE crm_owner IN SCHEMA public
            GRANT SELECT ON SEQUENCES TO crm_readonly;
        -- RLS applies to crm_readonly, and the policies call these.
        GRANT EXECUTE ON FUNCTION crm_current_org_id(), crm_current_user_id() TO crm_readonly;
    END IF;
    IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'crm_backup') THEN
        GRANT USAGE ON SCHEMA public TO crm_backup;
        GRANT SELECT ON ALL TABLES IN SCHEMA public TO crm_backup;
        GRANT SELECT ON ALL SEQUENCES IN SCHEMA public TO crm_backup;
        ALTER DEFAULT PRIVILEGES FOR ROLE crm_owner IN SCHEMA public
            GRANT SELECT ON TABLES TO crm_backup;
        ALTER DEFAULT PRIVILEGES FOR ROLE crm_owner IN SCHEMA public
            GRANT SELECT ON SEQUENCES TO crm_backup;
    END IF;
END
$$;
