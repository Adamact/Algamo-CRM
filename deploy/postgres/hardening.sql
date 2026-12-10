-- Älgamo CRM: role hardening on the shared Postgres cluster (#106). Idempotent.
-- Run as the postgres superuser, connected to the CRM database, after create_db.sql and
-- create_backup_role.sql, and again whenever this file changes:
--
--   sudo -u postgres psql -d crm -v ON_ERROR_STOP=1 -f deploy/postgres/hardening.sql
--
-- Plain SQL on purpose (no psql meta-commands), so tests/integration/test_db_privileges.py
-- applies exactly this file. Passwords are never here: set them interactively afterwards,
--   sudo -u postgres psql -c '\password crm_readonly'
-- and keep them only in the server env files and the offline copy (docs/secrets.md, OFF).
-- Not a numbered migration: roles are cluster objects and migrations run as crm_owner,
-- which cannot create roles. Database-level grants are repeated in the readonly_backup_grants
-- migration, so databases migrated later get them too.

-- 1. Roles ------------------------------------------------------------------------------
-- crm_readonly: ad-hoc support queries and restore verification (#110). Subject to RLS:
-- it sets app.org_id per organization like the app does.
DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'crm_readonly') THEN
        CREATE ROLE crm_readonly LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE NOREPLICATION;
    END IF;
    -- crm_backup (#13): BYPASSRLS so pg_dump sees every organization; read-only.
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'crm_backup') THEN
        CREATE ROLE crm_backup LOGIN NOSUPERUSER BYPASSRLS NOCREATEDB NOCREATEROLE NOREPLICATION;
    END IF;
END
$$;

ALTER ROLE crm_readonly NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE NOREPLICATION;
ALTER ROLE crm_readonly SET default_transaction_read_only = on;
ALTER ROLE crm_backup NOSUPERUSER BYPASSRLS NOCREATEDB NOCREATEROLE NOREPLICATION;
ALTER ROLE crm_backup SET default_transaction_read_only = on;
-- The runtime and owner roles never get more than they have (#4, #15).
ALTER ROLE crm_app NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE NOREPLICATION;
ALTER ROLE crm_owner NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE NOREPLICATION;

-- pg_read_all_data would let a role read every database in the cluster, the co-hosted
-- app's included. No CRM role may be a member.
DO $$
DECLARE
    member text;
BEGIN
    FOREACH member IN ARRAY ARRAY['crm_app', 'crm_owner', 'crm_readonly', 'crm_backup'] LOOP
        IF pg_has_role(member, 'pg_read_all_data', 'MEMBER') THEN
            EXECUTE format('REVOKE pg_read_all_data FROM %I', member);
        END IF;
    END LOOP;
END
$$;

-- 2. Connection limits: the CRM can never exhaust the cluster's max_connections. The API
-- (8) and worker (4) pools stay well below crm_app's 30 (DATABASE_POOL_MAX_SIZE).
ALTER ROLE crm_owner CONNECTION LIMIT 5;
ALTER ROLE crm_app CONNECTION LIMIT 30;
ALTER ROLE crm_readonly CONNECTION LIMIT 3;
ALTER ROLE crm_backup CONNECTION LIMIT 2;

-- 3. Timeouts for the runtime role: a runaway query or a forgotten transaction cannot hold
-- locks or connections. Long GDPR/purge jobs raise them with SET LOCAL in their own
-- transaction.
ALTER ROLE crm_app SET statement_timeout = '15s';
ALTER ROLE crm_app SET idle_in_transaction_session_timeout = '30s';
ALTER ROLE crm_app SET lock_timeout = '5s';

-- 4. This database: connect, read, and the same for tables created later. ---------------
DO $$
BEGIN
    EXECUTE format('GRANT CONNECT ON DATABASE %I TO crm_readonly, crm_backup', current_database());
END
$$;
GRANT USAGE ON SCHEMA public TO crm_readonly, crm_backup;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO crm_readonly, crm_backup;
GRANT SELECT ON ALL SEQUENCES IN SCHEMA public TO crm_readonly, crm_backup;
ALTER DEFAULT PRIVILEGES FOR ROLE crm_owner IN SCHEMA public
    GRANT SELECT ON TABLES TO crm_readonly, crm_backup;
ALTER DEFAULT PRIVILEGES FOR ROLE crm_owner IN SCHEMA public
    GRANT SELECT ON SEQUENCES TO crm_readonly, crm_backup;
-- The RLS policies call these; crm_readonly is subject to RLS (crm_backup bypasses it).
-- They exist once migrations ran (the readonly_backup_grants migration grants them too).
DO $$
BEGIN
    IF to_regprocedure('crm_current_org_id()') IS NOT NULL
       AND to_regprocedure('crm_current_user_id()') IS NOT NULL THEN
        GRANT EXECUTE ON FUNCTION crm_current_org_id(), crm_current_user_id() TO crm_readonly;
    END IF;
END
$$;
