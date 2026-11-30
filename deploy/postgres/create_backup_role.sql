-- The read-only role the nightly backup runs as (idempotent). Run as the postgres
-- superuser, interactively (it prompts for the password):
--
--   sudo -u postgres psql -d crm -f deploy/postgres/create_backup_role.sql
--
-- BYPASSRLS is required: pg_dump sets row_security = off and fails if row-level security
-- would hide rows, and FORCE RLS covers every org-scoped table. The role can read only the
-- `crm` database: explicit SELECT grants there instead of pg_read_all_data, which would
-- cover every database on the cluster (Attestro's too). Its password goes only into
-- /etc/crm/backup.env.

\set ON_ERROR_STOP on

SELECT current_database() = 'crm' AS in_crm \gset
\if :in_crm
\else
  \echo 'connect to the crm database: sudo -u postgres psql -d crm -f deploy/postgres/create_backup_role.sql'
  \quit
\endif

SET password_encryption = 'scram-sha-256';

SELECT 'CREATE ROLE crm_backup LOGIN NOSUPERUSER BYPASSRLS NOCREATEDB NOCREATEROLE NOREPLICATION'
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'crm_backup')
\gexec
ALTER ROLE crm_backup NOSUPERUSER BYPASSRLS NOCREATEDB NOCREATEROLE NOREPLICATION;
-- Reads only; never writes, even by accident.
ALTER ROLE crm_backup SET default_transaction_read_only = on;

GRANT CONNECT ON DATABASE crm TO crm_backup;
GRANT USAGE ON SCHEMA public TO crm_backup;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO crm_backup;
GRANT SELECT ON ALL SEQUENCES IN SCHEMA public TO crm_backup;
-- Tables and sequences the migrations (crm_owner) create later are readable too.
ALTER DEFAULT PRIVILEGES FOR ROLE crm_owner IN SCHEMA public GRANT SELECT ON TABLES TO crm_backup;
ALTER DEFAULT PRIVILEGES FOR ROLE crm_owner IN SCHEMA public GRANT SELECT ON SEQUENCES TO crm_backup;

\echo 'Set the password for crm_backup (goes into /etc/crm/backup.env as PGPASSWORD):'
\password crm_backup
\echo 'Done. Add crm_backup to the pg_hba.conf lines from deploy/postgres/pg_hba.snippet.'
