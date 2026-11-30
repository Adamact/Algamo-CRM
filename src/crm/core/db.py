"""PostgreSQL access: one async connection pool per process, plus the runtime-role guard.

Rules (docs/database.md):
- SQL is written as literals with `%s` / `%(name)s` parameters; identifiers only via
  `psycopg.sql.Identifier`. Never build SQL with f-strings (ruff S608).
- The runtime role must not be a superuser, must not have BYPASSRLS and must not own any
  table, otherwise row-level security would silently not apply or could be switched off
  (R3). `Database.open()` refuses to start.
"""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import psycopg
from fastapi import Request
from psycopg.rows import DictRow, dict_row, tuple_row
from psycopg_pool import AsyncConnectionPool

logger = logging.getLogger("crm.db")

HEALTH_TIMEOUT_SECONDS = 2.0
STARTUP_CONNECT_TIMEOUT_SECONDS = 5

_ROLE_QUERY = """
select r.rolsuper, r.rolbypassrls,
       exists (select 1 from pg_class c where c.relowner = r.oid and c.relkind in ('r', 'p'))
           as owns_tables
from pg_roles r where r.rolname = current_user
"""


class UnsafeDatabaseRole(RuntimeError):
    """The runtime database role could bypass row-level security."""


async def assert_safe_role(conn: psycopg.AsyncConnection) -> None:  # type: ignore[type-arg]
    """Raise UnsafeDatabaseRole if the connected role is a superuser, has BYPASSRLS or
    owns a table (a table owner can disable row-level security on it)."""
    async with conn.cursor(row_factory=tuple_row) as cur:
        await cur.execute(_ROLE_QUERY)
        row = await cur.fetchone()
    if row is None or row[0] or row[1] or row[2]:
        raise UnsafeDatabaseRole(
            "DATABASE_URL connects as a superuser, a role with BYPASSRLS or a role that "
            "owns tables; row-level security would not be guaranteed. Refusing to start "
            "(see docs/database.md)."
        )


async def verify_runtime_role(conninfo: str) -> None:
    """Startup guard. Raises UnsafeDatabaseRole; only warns if the database is unreachable.

    An unreachable database must not stop the API (health then reports `degraded`); every
    pool connection is checked again on connect, so an unsafe role can never be used.
    """
    try:
        conn = await psycopg.AsyncConnection.connect(
            conninfo, autocommit=True, connect_timeout=STARTUP_CONNECT_TIMEOUT_SECONDS
        )
    except psycopg.OperationalError:
        logger.warning("database unreachable at startup; role check deferred to first connect")
        return
    async with conn:
        await assert_safe_role(conn)


async def _configure_connection(conn: psycopg.AsyncConnection) -> None:  # type: ignore[type-arg]
    try:
        await assert_safe_role(conn)
    except UnsafeDatabaseRole:
        logger.error("rejected pool connection: role is superuser, BYPASSRLS or owns tables")
        raise
    await conn.commit()  # leave the connection idle, as the pool requires


class Database:
    """The process-wide pool. Created by the app factory, opened in the FastAPI lifespan."""

    def __init__(self, conninfo: str, *, max_size: int = 10) -> None:
        self._conninfo = conninfo
        self.pool: AsyncConnectionPool[psycopg.AsyncConnection[DictRow]] = AsyncConnectionPool(
            conninfo,
            min_size=1,
            max_size=max_size,
            open=False,
            name="crm",
            kwargs={"row_factory": dict_row},
            configure=_configure_connection,
        )

    async def open(self) -> None:
        await verify_runtime_role(self._conninfo)
        await self.pool.open(wait=False)

    async def close(self) -> None:
        await self.pool.close()

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[psycopg.AsyncConnection[DictRow]]:
        """`async with db.transaction() as conn:` commits on success, rolls back on error.

        The tenancy epic adds `org_transaction(org_id, actor)` on top of this, which sets
        `app.org_id` with `select set_config(..., %s, true)` inside the transaction.
        """
        async with self.pool.connection() as conn, conn.transaction():
            yield conn

    async def ping(self) -> bool:
        """True if `select 1` succeeds within HEALTH_TIMEOUT_SECONDS. Never raises."""
        try:
            async with asyncio.timeout(HEALTH_TIMEOUT_SECONDS):
                async with self.pool.connection(timeout=HEALTH_TIMEOUT_SECONDS) as conn:
                    await conn.execute("select 1")
        except Exception:
            logger.warning("database health check failed")
            return False
        return True


def get_db(request: Request) -> Database:
    """FastAPI dependency: `db: Annotated[Database, Depends(get_db)]`."""
    db: Database = request.app.state.db
    return db
