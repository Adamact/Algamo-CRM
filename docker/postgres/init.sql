-- Runs once, when the local Postgres volume is first created.
-- crm_dev is created by POSTGRES_DB; this adds the database the integration tests use.
-- Roles and grants (schema owner, runtime role without BYPASSRLS) are added in #4.
CREATE DATABASE crm_test;
