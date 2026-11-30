-- LOCAL DEVELOPMENT AND CI ONLY. Runs once, as the postgres superuser, when the local
-- Postgres volume is first created (docker compose). The production roles and database are
-- created by the server provisioning (#12) with real passwords from the server env file.
--
-- Role model (see docs/database.md):
--   crm_owner  owns the schema and every table; used only by `crm db-migrate`.
--   crm_app    runtime role for the API and worker; owns nothing, no BYPASSRLS, so
--              row-level security always applies to it.
-- The passwords below are local dummies that match .env.example.

CREATE ROLE crm_owner LOGIN PASSWORD 'crm_owner'
    NOSUPERUSER NOBYPASSRLS NOCREATEROLE NOCREATEDB;
CREATE ROLE crm_app LOGIN PASSWORD 'crm_app'
    NOSUPERUSER NOBYPASSRLS NOCREATEROLE NOCREATEDB;

-- crm_dev is created by POSTGRES_DB; hand it to the owner role.
-- Owning the database also makes crm_owner the owner of its public schema.
ALTER DATABASE crm_dev OWNER TO crm_owner;
CREATE DATABASE crm_test OWNER crm_owner;

REVOKE CONNECT, TEMPORARY ON DATABASE crm_dev FROM PUBLIC;
REVOKE CONNECT, TEMPORARY ON DATABASE crm_test FROM PUBLIC;
GRANT CONNECT ON DATABASE crm_dev TO crm_app;
GRANT CONNECT ON DATABASE crm_test TO crm_app;
