-- Create the CRM's roles and database in the existing Postgres cluster (idempotent).
-- Run as the postgres superuser, interactively (it prompts for the two passwords):
--
--   sudo -u postgres psql -v db=crm -f deploy/postgres/create_db.sql
--
-- Role names are fixed: the migrations grant to `crm_app` by name (docs/database.md), so
-- a second instance (crm-staging) needs its own cluster, not just its own database
-- (docs/operations.md, "Staging").
--
-- crm_owner  owns the schema and every table; used only by `crm db-migrate` / `db-seed`.
-- crm_app    runtime role for the API and worker; owns nothing, no BYPASSRLS, so
--            row-level security always applies (the app refuses to start otherwise).
-- Passwords are never in this file: \password below asks for them (scram-sha-256).

\set ON_ERROR_STOP on

\if :{?db}
\else
  \echo 'usage: sudo -u postgres psql -v db=crm -f deploy/postgres/create_db.sql'
  \quit
\endif

SET password_encryption = 'scram-sha-256';

SELECT 'CREATE ROLE crm_owner LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE NOREPLICATION'
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'crm_owner')
\gexec

SELECT 'CREATE ROLE crm_app LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE NOREPLICATION'
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'crm_app')
\gexec

-- Existing roles are brought back to the safe attributes (a no-op on a fresh cluster).
ALTER ROLE crm_owner NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE NOREPLICATION;
ALTER ROLE crm_app NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE NOREPLICATION;

SELECT format('CREATE DATABASE %I OWNER crm_owner ENCODING ''UTF8'' TEMPLATE template0', :'db')
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = :'db')
\gexec

-- Only the CRM roles may connect; no other role on the cluster (Attestro's) gets in.
SELECT format('REVOKE CONNECT, TEMPORARY ON DATABASE %I FROM PUBLIC', :'db') \gexec
SELECT format('GRANT CONNECT ON DATABASE %I TO crm_owner, crm_app', :'db') \gexec

-- The schema itself (tables, default privileges for crm_app) comes from the migrations:
--   uv run crm db-migrate   (as crm_owner, see deploy/deploy.sh)

\echo 'Set the password for crm_owner (goes into MIGRATION_DATABASE_URL):'
\password crm_owner
\echo 'Set the password for crm_app (goes into DATABASE_URL):'
\password crm_app

\echo 'Done. Add the lines from deploy/postgres/pg_hba.snippet to pg_hba.conf and reload.'
