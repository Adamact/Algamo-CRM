"""Integration-test harness against a real PostgreSQL 16 (see docs/testing.md).

- The first worker of a run migrates a template database once; every pytest-xdist worker
  gets its own copy (`CREATE DATABASE ... TEMPLATE`), dropped again on teardown.
- Database names are `crm_test_<run>_<worker>` and `crm_test_<run>_tpl`. Each worker keeps a
  connection open to its database for the whole session, so a database group without any
  connection belongs to a crashed run and is dropped by the next run.
- `app_conn`, `app_pool` and `client` connect as **crm_app**, so row-level security applies
  exactly as in production. `owner_conn` (crm_owner) is for setup only.

Connection settings come from the environment (defaults: the local docker compose service):
  TEST_DATABASE_ADMIN_URL  a role that may CREATE/DROP DATABASE (local: the postgres superuser)
  TEST_DATABASE_OWNER_URL  the schema-owner role (crm_owner)
  TEST_DATABASE_APP_URL    the runtime role (crm_app)
The database name in these URLs is replaced per worker.
"""

import os
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from dataclasses import dataclass
from types import SimpleNamespace

import httpx
import psycopg
import pytest
from fastapi import FastAPI
from psycopg import sql
from psycopg.conninfo import make_conninfo
from psycopg.rows import DictRow, dict_row
from psycopg_pool import AsyncConnectionPool

from crm.core import migrate
from crm.core.config import get_settings
from crm.main import create_app
from crm.security import ratelimit
from crm.security.csrf import CSRF_HEADER
from crm.seed.runner import KEEP_ON_RESET

ADMIN_URL = os.environ.get(
    "TEST_DATABASE_ADMIN_URL", "postgresql://postgres:postgres@127.0.0.1:5437/postgres"
)
OWNER_URL = os.environ.get(
    "TEST_DATABASE_OWNER_URL", "postgresql://crm_owner:crm_owner@127.0.0.1:5437/crm_test"
)
APP_URL = os.environ.get(
    "TEST_DATABASE_APP_URL", "postgresql://crm_app:crm_app@127.0.0.1:5437/crm_test"
)

PREFIX = "crm_test_"

# The rate limiter counts in fixed wall-clock windows (crm.security.ratelimit). A test that
# sends N requests and expects request N + 1 refused fails when a slow runner crosses a
# window boundary between them (#365), so during each test the limiter's clock stands still
# one second into a day: the start of every minute, hour and day window.
RATE_LIMIT_NOW = 1_798_761_601.0  # 2027-01-01 00:00:01 UTC
# Serializes template creation, copies and cleanup across workers and concurrent runs.
HARNESS_LOCK_KEY = 0x63726D5F74657374  # "crm_test"

AppConnection = psycopg.AsyncConnection[DictRow]


@dataclass(frozen=True)
class HarnessDatabase:
    name: str
    owner_url: str
    app_url: str


def url_for(base: str, dbname: str) -> str:
    """`base` with its database name replaced (works for URLs and key=value strings)."""
    return make_conninfo(base, dbname=dbname)


def _admin() -> psycopg.Connection:  # type: ignore[type-arg]
    return psycopg.connect(ADMIN_URL, autocommit=True)


def _drop(admin: psycopg.Connection, name: str) -> None:  # type: ignore[type-arg]
    admin.execute(sql.SQL("drop database if exists {} with (force)").format(sql.Identifier(name)))


def _create(admin: psycopg.Connection, name: str, template: str | None = None) -> None:  # type: ignore[type-arg]
    owner = psycopg.conninfo.conninfo_to_dict(OWNER_URL).get("user", "crm_owner")
    if template is None:
        query = sql.SQL("create database {} owner {}").format(
            sql.Identifier(name), sql.Identifier(str(owner))
        )
    else:
        query = sql.SQL("create database {} template {} owner {}").format(
            sql.Identifier(name), sql.Identifier(template), sql.Identifier(str(owner))
        )
    admin.execute(query)


def _run_of(name: str) -> str:
    return name[len(PREFIX) :].split("_", 1)[0]


def drop_crashed_runs(admin: psycopg.Connection, current_run: str) -> list[str]:  # type: ignore[type-arg]
    """Drop `crm_test_*` databases of other runs that have no open connection at all."""
    rows = admin.execute(
        """
        select d.datname,
               (select count(*) from pg_stat_activity a where a.datname = d.datname)
        from pg_database d
        where d.datname like 'crm\\_test\\_%'
        """
    ).fetchall()
    groups: dict[str, list[tuple[str, int]]] = {}
    for name, connections in rows:
        groups.setdefault(_run_of(name), []).append((name, connections))
    dropped = []
    for run, members in groups.items():
        if run == current_run or any(connections for _, connections in members):
            continue
        for name, _ in members:
            _drop(admin, name)
            dropped.append(name)
    return dropped


def _run_id(config: pytest.Config) -> str:
    workerinput = getattr(config, "workerinput", None)
    if workerinput is not None:
        return str(workerinput["testrunuid"])[:10]
    if not hasattr(config, "_crm_run_id"):
        config._crm_run_id = uuid.uuid4().hex[:10]  # type: ignore[attr-defined]
    return config._crm_run_id  # type: ignore[attr-defined, no-any-return]


@pytest.fixture(autouse=True)
def _rate_limit_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every request of a test lands in the same rate-limit window (#365). Keys stay apart
    between tests: each app and RateLimiter has its own namespace."""
    monkeypatch.setattr(ratelimit, "time", SimpleNamespace(time=lambda: RATE_LIMIT_NOW))


@pytest.fixture(scope="session")
def test_database(request: pytest.FixtureRequest) -> Iterator[HarnessDatabase]:
    run = _run_id(request.config)
    worker = os.environ.get("PYTEST_XDIST_WORKER", "main")
    template = f"{PREFIX}{run}_tpl"
    name = f"{PREFIX}{run}_{worker}"

    with _admin() as admin:
        admin.execute("select pg_advisory_lock(%s)", (HARNESS_LOCK_KEY,))
        try:
            exists = admin.execute(
                "select 1 from pg_database where datname = %s", (template,)
            ).fetchone()
            if exists is None:
                drop_crashed_runs(admin, run)
                _create(admin, template)
                # The migration connection is closed before the template is copied.
                migrate.migrate(
                    url_for(OWNER_URL, template),
                    migrate.default_migrations_dir(),
                    report=lambda _line: None,
                )
            _drop(admin, name)
            _create(admin, name, template=template)
            keepalive = psycopg.connect(url_for(OWNER_URL, name), autocommit=True)
        finally:
            admin.execute("select pg_advisory_unlock(%s)", (HARNESS_LOCK_KEY,))

    try:
        yield HarnessDatabase(name, url_for(OWNER_URL, name), url_for(APP_URL, name))
    finally:
        keepalive.close()
        with _admin() as admin:
            admin.execute("select pg_advisory_lock(%s)", (HARNESS_LOCK_KEY,))
            try:
                _drop(admin, name)
                siblings = admin.execute(
                    "select count(*) from pg_database where datname like %s and datname <> %s",
                    (f"{PREFIX}{run}\\_%", template),
                ).fetchone()
                if siblings is not None and siblings[0] == 0:
                    _drop(admin, template)
            finally:
                admin.execute("select pg_advisory_unlock(%s)", (HARNESS_LOCK_KEY,))


@pytest.fixture
def admin_conn() -> Iterator[psycopg.Connection]:  # type: ignore[type-arg]
    """Superuser-level connection for cluster-wide setup (roles, extra databases)."""
    with _admin() as conn:
        yield conn


@pytest.fixture
def empty_database(
    test_database: HarnessDatabase,
    admin_conn: psycopg.Connection,  # type: ignore[type-arg]
) -> Iterator[HarnessDatabase]:
    """A fresh, unmigrated database owned by crm_owner (for migration tests)."""
    name = f"{test_database.name}_e{uuid.uuid4().hex[:6]}"
    _create(admin_conn, name)
    try:
        yield HarnessDatabase(name, url_for(OWNER_URL, name), url_for(APP_URL, name))
    finally:
        _drop(admin_conn, name)


@pytest.fixture
async def owner_conn(test_database: HarnessDatabase) -> AsyncIterator[AppConnection]:
    """crm_owner connection (autocommit) for test setup such as creating tables."""
    async with await psycopg.AsyncConnection.connect(
        test_database.owner_url, autocommit=True, row_factory=dict_row
    ) as conn:
        yield conn


@pytest.fixture
async def app_conn(test_database: HarnessDatabase) -> AsyncIterator[AppConnection]:
    """crm_app connection (autocommit): what the API sees, with RLS applied."""
    async with await psycopg.AsyncConnection.connect(
        test_database.app_url, autocommit=True, row_factory=dict_row
    ) as conn:
        yield conn


@pytest.fixture
async def app_pool(
    test_database: HarnessDatabase,
) -> AsyncIterator[AsyncConnectionPool[AppConnection]]:
    pool: AsyncConnectionPool[AppConnection] = AsyncConnectionPool(
        test_database.app_url,
        min_size=1,
        max_size=4,
        open=False,
        kwargs={"row_factory": dict_row},
    )
    await pool.open(wait=True, timeout=10)
    try:
        yield pool
    finally:
        await pool.close()


@pytest.fixture
async def app(
    test_database: HarnessDatabase, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[FastAPI]:
    """The real app, lifespan included, wired to this worker's database as crm_app."""
    monkeypatch.setenv("DATABASE_URL", test_database.app_url)
    monkeypatch.setenv("MIGRATION_DATABASE_URL", test_database.owner_url)
    get_settings.cache_clear()
    application = create_app()
    # Rate-limit counters per test: Redis is shared, and every test client has one IP.
    application.state.rate_limit_namespace = f"crm:test:{uuid.uuid4().hex}"
    async with application.router.lifespan_context(application):
        yield application


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    """Sends `Origin: APP_BASE_URL` like a browser on the CRM's own pages, so state-changing
    requests pass the CSRF Origin check."""
    transport = httpx.ASGITransport(app=app)
    origin = app.state.settings.app_base_url
    async with httpx.AsyncClient(
        transport=transport, base_url="http://test", headers={**CSRF_HEADER, "Origin": origin}
    ) as c:
        yield c


@pytest.fixture
def truncate_all(
    owner_conn: AppConnection,
) -> Callable[[], Awaitable[None]]:
    """`await truncate_all()` empties every table except schema_migrations and the
    reference data a migration fills (gdpr_erasable_tables, #116)."""

    async def _truncate() -> None:
        cur = await owner_conn.execute(
            "select tablename from pg_tables where schemaname = 'public' and tablename <> all(%s)",
            (list(KEEP_ON_RESET),),
        )
        tables = [row["tablename"] for row in await cur.fetchall()]
        if tables:
            await owner_conn.execute(
                sql.SQL("truncate {} restart identity cascade").format(
                    sql.SQL(", ").join(sql.Identifier(t) for t in tables)
                )
            )

    return _truncate
