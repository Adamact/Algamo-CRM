# Database

PostgreSQL 16, accessed with psycopg 3 and plain SQL. No ORM. Code: `src/crm/core/db.py` (pool, transactions, role guard) and `src/crm/core/migrate.py` (migrations).

## Roles

| Role | Attributes | Used by | Owns |
|:--|:--|:--|:--|
| `crm_owner` | `LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEROLE NOCREATEDB` | `crm db-migrate`, `crm db-status` (`MIGRATION_DATABASE_URL`) | the database, the `public` schema, every table |
| `crm_app` | `LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEROLE NOCREATEDB` | API and worker (`DATABASE_URL`) | nothing |

- `crm_app` gets `SELECT, INSERT, UPDATE, DELETE` on tables and `USAGE, SELECT` on sequences through `ALTER DEFAULT PRIVILEGES FOR ROLE crm_owner` (in `0001_baseline.sql`), so every table a migration creates is usable without extra grants. It cannot create, alter or drop tables.
- Because `crm_app` owns no table and has no `BYPASSRLS`, row-level security always applies to it ([R3](hard-rules.md#r3-tenant-isolation)).
- `CONNECT` is revoked from `PUBLIC` on the CRM databases and granted to `crm_app`.
- **Startup guard:** the API and the worker check the connected role on boot and refuse to start if it is a superuser, has `BYPASSRLS` or owns any table (a table owner can switch row-level security off), in every `APP_ENV`. If the database is unreachable at boot, the API still starts (health reports `degraded`) and every new pool connection runs the same check before it is used.
- Locally, `docker/postgres/init.sql` creates both roles (dummy passwords that match `.env.example`) and the `crm_dev` and `crm_test` databases owned by `crm_owner`. On the server the roles are created during provisioning (#12) with real passwords. Credentials live only in env files, never in code or docs.

## Connections and SQL

- One `psycopg_pool.AsyncConnectionPool` per process (`min_size=1`, `max_size=DATABASE_POOL_MAX_SIZE`, default 8; the worker uses at most 4), well below `crm_app`'s connection limit of 30 (#106), opened in the FastAPI lifespan and closed on shutdown. Rows are dicts (`dict_row`).
- `async with db.transaction() as conn:` commits on success and rolls back on any exception. Get `db` with the `get_db` dependency.
- Organization data goes through the tenancy helpers in `crm.tenant.tx` on top of it: `org_tx(ctx, source)` for requests, `system_tx(db, org_id, source)` for jobs, `user_tx(db, user_id)` for the user's own memberships. They set `app.org_id`, `app.user_id`, `app.actor_type`, `app.source` and `app.request_id` with `select set_config(name, %s, true)` (the transaction-local `SET LOCAL` equivalent that accepts a bind parameter). Never format an id into a `SET` statement. See [architecture/multi-tenancy.md](architecture/multi-tenancy.md#requests-and-transactions).
- SQL strings are literals with `%s` / `%(name)s` parameters. Identifiers (table or column names chosen at runtime) only via `psycopg.sql.Identifier`. Ruff `S608` rejects string-built SQL.
- `GET /api/health` runs `select 1` with a 2 second timeout: `200 {"status": "ok", "db": "ok"}` or `503 {"status": "degraded", "db": "error"}`, never with error details.

## Migrations

- Files: `migrations/NNNN_snake_case_name.sql`, four digits, starting at `0001`, contiguous, no duplicates. Only SQL; data backfills are SQL that runs inside the database.
- `uv run crm db-migrate` connects as `MIGRATION_DATABASE_URL`, takes `pg_advisory_lock` (two deploys cannot race), and applies each pending file in its own transaction. A failing file is rolled back completely and nothing after it runs.
- Applied migrations are recorded in `schema_migrations(version, name, checksum, applied_at, applied_by)` with the file's SHA-256 (line endings normalized to LF).
- The runner refuses to do anything (non-zero exit) when an applied file was edited, renamed or deleted, when numbering has gaps or duplicates, or when a new file is numbered below an applied one.
- `uv run crm db-migrate --check` validates files and checksums and lists pending migrations without applying or creating anything (CI and the deploy script). `uv run crm db-status` lists applied and pending migrations.
- **Never edit a migration that is on `main` or applied to any shared database.** Add a new one. Numbers are allocated at landing time; see [CONTRIBUTING.md](../CONTRIBUTING.md#stack-and-conventions).
- Old code must keep working while a migration runs (the deploy runs `db-migrate`, then restarts the services). Destructive changes are split across two deploys: **expand** (add the new column or table, write both), **backfill**, then **contract** (drop the old one) in a later release.

## Schema conventions

- **Tables:** plural `snake_case`. Primary key `id uuid primary key default gen_random_uuid()`. Postgres 16 has no native `uuidv7()`; if time-ordered ids are needed later, generate them in the app.
- **Timestamps:** always `timestamptz`. `created_at timestamptz not null default now()` and `updated_at timestamptz not null default now()`, with `updated_at` kept current by the shared trigger:

  ```sql
  create trigger companies_set_updated_at before update on companies
      for each row execute function set_updated_at();
  ```

- **Business tables** (everything organization data lives in) follow the org-scoped table convention in [architecture/multi-tenancy.md](architecture/multi-tenancy.md#org-scoped-table-convention), with a copy-paste template in [architecture/org-table-template.sql](architecture/org-table-template.sql):
  - `organization_id uuid not null`, `unique (organization_id, id)` for composite foreign keys, an index starting with `organization_id`, and `select crm_enable_org_rls('<table>')` (ENABLE + FORCE row-level security and the `org_isolation` policy).
  - Audit columns `created_at`, `created_by_user_id`, `updated_at`, `updated_by_user_id`; soft delete `deleted_at`, `deleted_by_user_id` (#21). Field-level history via `crm_track_history` ([architecture/history-and-audit.md](architecture/history-and-audit.md)).
  - `crm_app` has no `DELETE` on tables created from migration `0004` on; a table that needs physical deletes grants it explicitly.
- **Global tables:** a table without `organization_id` must be listed in `GLOBAL_TABLES` in `src/crm/core/db_tables.py` (today: `schema_migrations`, `users`, `user_sessions`, `auth_login_failures`, `auth_login_locks`, `organizations`, the user-scoped `mail_accounts` and `mail_account_credentials` (#67); Microsoft sign-in adds `user_identities`, `oauth_states`; the user-scoped `user_notice_dismissals` holds dismissed platform notices, #114). The isolation suite (#20) fails on any other table without `organization_id`.
- **Optimistic concurrency:** `updated_at` is the token. The client sends `expected_updated_at`, updates use `where id = %s and updated_at = %s`; zero rows updated means someone else changed the record, and the API answers `409` (#16). No `version` column. Many members of a partner organization may edit the same record.
- **Money:** `numeric(14,2)` plus `currency char(3) not null default 'SEK'`. Never float. Sent to the frontend as a decimal string.
- **Configurable lists** (pipeline stages, sponsorship packages, …) are lookup tables per organization, not Postgres enums.
- **Indexes:** index every foreign key. Organization-scoped indexes start with `organization_id`.
- **Swedish sorting:** name columns that the UI sorts use `collate "sv-SE-x-icu"` so Å, Ä and Ö sort after Z (`0001_baseline.sql` makes sure the collation exists). Search uses `pg_trgm` and `unaccent`.
- **Emails** are stored normalized with `normalize_email()` from `src/crm/core/text.py` (NFC, trimmed, lower-cased) and looked up the same way. No `citext`: its case folding of non-ASCII letters depends on the server's `LC_CTYPE`.
