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

### CI shards

CI runs the integration suite as three parallel jobs, `backend-integration shard 1..3` (#364). Each job sets `CRM_TEST_SHARD` (1-based) and `CRM_TEST_SHARDS`, and `tests/conftest.py` keeps only that shard's share of the integration test modules. A module always stays whole, so module fixtures still apply. The plan in `tests/ci_shards.py` gives each shard about the same number of tests and depends only on the collected test ids, so every test runs in exactly one shard. The required check `backend-integration` is a small job that is green only when every shard passed.

- Without the two variables nothing is deselected, so a local run still runs the whole suite. To reproduce one CI shard: `CRM_TEST_SHARD=2 CRM_TEST_SHARDS=3 uv run pytest -m integration -n auto`.
- To change the number of shards, change only the `shard` list in `.github/workflows/ci.yml`.

### IMAP tests and GreenMail (#126)

The IMAP integration tests (`test_imap_provider.py`, `test_imap_isolation.py`) talk to a
real IMAP server: GreenMail, never a real mailbox. Start it with
`docker compose up -d greenmail` (IMAPS on 127.0.0.1:3993, its user API on 3880; it is in
the `imap` profile, so a plain `docker compose up -d` leaves it out). Each test creates its
own fictional user through the API and pins GreenMail's self-signed certificate. Without
GreenMail the tests are skipped locally; CI runs GreenMail as a service container in every
integration shard and sets `CRM_REQUIRE_GREENMAIL=1`, so there they fail instead. Point
them elsewhere with `CRM_TEST_IMAP_HOST`, `CRM_TEST_IMAP_PORT` and
`CRM_TEST_GREENMAIL_API`. See [email/imap.md](email/imap.md).

## End-to-end tests

Playwright (#259) runs the built frontend against the real API and worker, in Chromium and WebKit. Use it for what jsdom cannot check: layout and sideways scrolling on phones, the service worker and offline page, switching organization, and flows that need the worker (imports). Everything else stays in vitest (`npm run test`) and pytest.

| Spec (`frontend/e2e/`) | What it checks | Projects |
|:--|:--|:--|
| `mobile.spec.ts` (#132) | the lists, a record page, the kanban, Följ upp idag and Översikt fit 360 px without sideways scrolling | iPhone 13 (WebKit), Pixel 7 (Chromium) |
| `two-orgs.spec.ts` (R3) | Jörgen Älvström switches from Demo Programvara to Demo Partnerförening; the lists then show only the active organization's records | all three |
| `pwa.spec.ts` (#133) | no manifest errors; offline, a page shows the offline page; Cache Storage holds only `crm-static-*` | Desktop Chrome |
| `import-commit.spec.ts` (#60) | the import wizard from upload to Importera, with the worker committing | Desktop Chrome |

Every spec also runs axe on the pages it visits (serious and critical violations fail, as in `src/test/a11y.ts`, but in a real browser, so rules that need layout run too), and fails if the browser requests any other origin than ours (R1: nothing reaches Microsoft Graph).

**Run them locally** against your dev database and Redis, migrated and seeded:

```bash
docker compose up -d
uv run crm db-migrate
uv run crm db-seed --reset            # the specs sign in as the seeded users (docs/seeding.md)
cd frontend
npx playwright install chromium webkit  # once, and after Playwright upgrades
npm run e2e                             # or: npx playwright test --project desktop e2e/pwa.spec.ts
```

`playwright.config.ts` starts its own stack next to your dev servers: the API on port 8030 with the test login and the in-memory mail provider (`MAIL_PROVIDER_MODE=fake`), the worker, and `vite preview` of a fresh build on 4173, proxying `/api` to 8030. Change the ports with `E2E_API_PORT` and `E2E_PORT`; point `DATABASE_URL`, `MIGRATION_DATABASE_URL` and `REDIS_URL` elsewhere to keep your dev data out of it. The import spec adds two companies per run, with names unique to the run. If another worker uses the same Redis database (another dev stack, say), it may take the import jobs: give the e2e stack its own Redis database index.

A failed test keeps a screenshot and a trace in `frontend/test-results/`; `npx playwright show-trace <trace.zip>` replays it. CI uploads them with the HTML report as the `playwright-report` artifact.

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

The rate limiter (`crm.security.ratelimit`) counts in fixed wall-clock windows from `time.time()`, not from `clock`. In integration tests an autouse fixture (`_rate_limit_clock` in `tests/integration/conftest.py`) stops that clock one second into a day for the whole test. Otherwise a test that sends 30 requests and expects the 31st refused fails whenever a slow run crosses a minute boundary between them (#365). A test that needs the window to move on patches `ratelimit.time` itself.

## Cross-organization tests

The isolation suite in `tests/integration/isolation/` (#20) runs with the other integration tests (`uv run pytest -m integration tests/integration/isolation -s` alone). It needs no per-endpoint test code:

- **Schema contract:** every table in `public` has `organization_id` (FK, leading index), `deleted_at`, the history and hard-delete triggers, forced row-level security with a policy for `crm_app` and no `DELETE` for `crm_app`, unless it is in `GLOBAL_TABLES` or the allowlist with a reason. Global rules: `crm_app` is not a superuser, has no `BYPASSRLS`, owns nothing; every `SECURITY DEFINER` function sets `search_path` and is not executable by `PUBLIC`.
- **Endpoint contract:** every `org_endpoint` is called by organization A with organization B's ids (its `isolation` fixture): 404, or 403 for a forbidden write, B unchanged, none of B's ids in the response. Read-only members get 403 on every endpoint they lack the permission for; list endpoints never return B's rows.
- **Raw SQL, search, concurrency, jobs:** `select *` as `crm_app` in A shows only A's rows; a search for `ängsbacka` finds only A's record; a user in both organizations firing requests at both concurrently never gets mixed data; `assert_job_isolated()` for background jobs.
- **Negative controls** prove the checkers catch a broken table, a leaky endpoint and a job writing into another organization.

How to add a table, an endpoint or a fixture: [CONTRIBUTING.md](../CONTRIBUTING.md#adding-an-org-scoped-table-or-endpoint).

## Test data

Fixtures and factories contain **fictional data only** (R2): email domains `*.example` or `*.test`, clearly made-up names, no real organization or personal identity numbers. The pattern for factory functions is in `tests/factories/__init__.py`; the fictional-data library arrives in #11.
