# Testing

## Unit and integration tests

| | Unit | Integration |
|:--|:--|:--|
| Where | `tests/unit/` | `tests/integration/` (every module sets `pytestmark = pytest.mark.integration`) |
| Needs | nothing | Postgres 16 from `docker compose up -d` |
| Run | `uv run pytest` | `uv run pytest -m integration` (parallel: `-n 4`) |

`uv run pytest` skips integration tests by default (`-m 'not integration'` in `pyproject.toml`). Run integration tests whenever SQL, migrations or endpoints change. History (R4) and isolation (R3) are always proven against a real Postgres, never mocks.

Unit tests never read your local `.env`: `tests/conftest.py` sets dummy settings and disables the env file.

## The integration harness

`tests/integration/conftest.py` gives every pytest-xdist worker its own database:

- The first worker of a run migrates a template database `crm_test_<run>_tpl` once. Each worker then gets `crm_test_<run>_<worker>` as a copy (`CREATE DATABASE ... TEMPLATE`), dropped again at the end of the run, together with the template.
- A run that was killed leaves its databases behind with no open connection. The next run drops every such `crm_test_*` group before it starts, so nothing accumulates. A run in progress always keeps a connection open, so two runs at the same time (for example two worktrees) do not disturb each other.

Fixtures:

| Fixture | What it is |
|:--|:--|
| `test_database` | names and URLs of this worker's database (session) |
| `owner_conn` | async connection as `crm_owner`, autocommit, for setup such as creating tables |
| `app_conn` | async connection as **`crm_app`**, autocommit: what the API sees, with row-level security applied |
| `app_pool` | an `AsyncConnectionPool` as `crm_app` |
| `app` / `client` | the real app (lifespan included) wired to this worker's database, and an `httpx.AsyncClient` for it |
| `truncate_all` | `await truncate_all()` empties every table except `schema_migrations` and the reference data a migration fills (`gdpr_erasable_tables`) |
| `admin_conn` | connection that may create roles and databases (role and migration tests only) |
| `empty_database` | a fresh, unmigrated database owned by `crm_owner` (migration tests) |

Connection settings come from the environment, with defaults for the local docker service on `127.0.0.1:5437`:

- `TEST_DATABASE_ADMIN_URL`: a role that may `CREATE` and `DROP DATABASE`. Locally the `postgres` superuser, because `crm_owner` deliberately has no `CREATEDB`.
- `TEST_DATABASE_OWNER_URL`: `crm_owner`.
- `TEST_DATABASE_APP_URL`: `crm_app`.

The database name in these URLs is replaced per worker.

## Running on Windows

Start Docker Desktop, then `docker compose up -d`. psycopg's async mode cannot use Windows' default `ProactorEventLoop`, so `tests/conftest.py` switches to the selector loop on Windows, and `crm serve` does the same for uvicorn. Nothing else differs from Linux.

If your local Postgres volume was created before the roles existed (before #4), recreate it once. This deletes only the CRM's local development data:

```bash
docker compose down -v
docker compose up -d
uv run crm db-migrate
```

## Time and DST

Tests run with `TZ=Europe/Stockholm`. Code reads the time from `crm.core.clock` (`clock.now()` is an aware UTC datetime, `clock.today()` is the Swedish calendar day), never from `datetime.now()`, so tests can freeze it:

```python
from datetime import UTC, datetime
from crm.core import clock

# Daylight saving time ends on the last Sunday of October: at 03:00 CEST the clocks go
# back to 02:00 CET, so 02:30 happens twice and 25 Oct 2026 is 25 hours long.
with clock.freeze(datetime(2026, 10, 25, 0, 30, tzinfo=UTC)):
    clock.now().astimezone(clock.STOCKHOLM)  # 02:30 CEST
with clock.freeze(datetime(2026, 10, 25, 1, 30, tzinfo=UTC)):
    clock.now().astimezone(clock.STOCKHOLM)  # 02:30 CET
```

Follow-up timers ("remind me in 3 days") must count Swedish calendar days, not 24-hour blocks; test them across this boundary.

## Cross-organization tests

The isolation suite in `tests/integration/isolation/` (#20) runs with the other integration tests (`uv run pytest -m integration tests/integration/isolation -s` alone). It needs no per-endpoint test code:

- **Schema contract:** every table in `public` has `organization_id` (FK, leading index), `deleted_at`, the history and hard-delete triggers, forced row-level security with a policy for `crm_app` and no `DELETE` for `crm_app`, unless it is in `GLOBAL_TABLES` or the allowlist with a reason. Global rules: `crm_app` is not a superuser, has no `BYPASSRLS`, owns nothing; every `SECURITY DEFINER` function sets `search_path` and is not executable by `PUBLIC`.
- **Endpoint contract:** every `org_endpoint` is called by organization A with organization B's ids (its `isolation` fixture): 404, or 403 for a forbidden write, B unchanged, none of B's ids in the response. Read-only members get 403 on every endpoint they lack the permission for; list endpoints never return B's rows.
- **Raw SQL, search, concurrency, jobs:** `select *` as `crm_app` in A shows only A's rows; a search for `ängsbacka` finds only A's record; a user in both organizations firing requests at both concurrently never gets mixed data; `assert_job_isolated()` for background jobs.
- **Negative controls** prove the checkers catch a broken table, a leaky endpoint and a job writing into another organization.

How to add a table, an endpoint or a fixture: [CONTRIBUTING.md](../CONTRIBUTING.md#adding-an-org-scoped-table-or-endpoint).

## Test data

Fixtures and factories contain **fictional data only** (R2): email domains `*.example` or `*.test`, clearly made-up names, no real organization or personal identity numbers. The pattern for factory functions is in `tests/factories/__init__.py`; the fictional-data library arrives in #11.
