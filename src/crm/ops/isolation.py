"""`crm ops-check-isolation` (#106): verify, with the running app's own credentials, that the
CRM cannot reach beyond itself. One OK/FAIL line per check; exit code 1 on any failure.

- Postgres: the runtime role is not a superuser, has no BYPASSRLS, has a connection limit
  and the statement / idle-in-transaction / lock timeouts; connecting to database
  `postgres` is refused.
- Redis: FLUSHALL and CONFIG GET are denied to the CRM's ACL user.

The Redis checks never run a destructive command: FLUSHALL is only *queued* inside
MULTI and the transaction is always discarded. A denied command is refused when it is
queued (NOPERM), so a missing ACL shows as FAIL without flushing anything.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

import psycopg
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from redis.asyncio import Redis
from redis.exceptions import NoPermissionError, ResponseError

from crm.core.config import Settings

TIMEOUTS = ("statement_timeout", "idle_in_transaction_session_timeout", "lock_timeout")


@dataclass(frozen=True)
class Check:
    name: str
    ok: bool
    detail: str = ""

    def line(self) -> str:
        return f"{'OK  ' if self.ok else 'FAIL'} {self.name}" + (
            f": {self.detail}" if self.detail else ""
        )


DbConnect = Callable[[str], Awaitable[Any]]
RedisFactory = Callable[[str], Any]


async def _db_checks(conninfo: str, connect: DbConnect) -> list[Check]:
    checks: list[Check] = []
    async with await connect(conninfo) as conn:
        cur = await conn.execute(
            "select rolsuper, rolbypassrls, rolconnlimit from pg_roles where rolname = current_user"
        )
        row = await cur.fetchone()
        superuser, bypass, limit = row if row else (True, True, -1)
        checks.append(Check("db role is not a superuser", not superuser))
        checks.append(Check("db role has no BYPASSRLS", not bypass))
        checks.append(Check("db role has a connection limit", limit > 0, f"rolconnlimit={limit}"))
        for name in TIMEOUTS:
            cur = await conn.execute(f"show {name}")  # fixed names only, never input
            value = (await cur.fetchone())[0]
            checks.append(Check(f"db {name} is set", value not in ("0", "0ms"), value))

    other = make_conninfo(conninfo, dbname="postgres")
    try:
        async with await connect(other):
            refused = False
    except psycopg.OperationalError:
        refused = True
    checks.append(Check("connecting to database postgres is refused", refused))
    return checks


async def _redis_checks(url: str, factory: RedisFactory) -> list[Check]:
    client = factory(url)
    checks: list[Check] = []
    try:
        await client.execute_command("MULTI")
        try:
            await client.execute_command("FLUSHALL")
            flush_denied = False  # it was queued: the ACL would allow it
        except (NoPermissionError, ResponseError) as error:
            flush_denied = "NOPERM" in str(error).upper() or isinstance(error, NoPermissionError)
        finally:
            await client.execute_command("DISCARD")
        checks.append(Check("redis FLUSHALL is denied", flush_denied))
        try:
            await client.execute_command("CONFIG", "GET", "maxmemory")
            config_denied = False
        except (NoPermissionError, ResponseError):
            config_denied = True
        checks.append(Check("redis CONFIG GET is denied", config_denied))
    finally:
        await client.aclose()
    return checks


async def run_checks(
    settings: Settings,
    *,
    connect: DbConnect | None = None,
    redis_factory: RedisFactory | None = None,
) -> list[Check]:
    connect = connect or psycopg.AsyncConnection.connect
    redis_factory = redis_factory or (
        lambda url: Redis.from_url(url, single_connection_client=True, socket_timeout=5)
    )
    conninfo = settings.database_url.get_secret_value()
    conninfo_to_dict(conninfo)  # fail early on a malformed URL
    checks = await _db_checks(conninfo, connect)
    checks += await _redis_checks(settings.redis_url.get_secret_value(), redis_factory)
    return checks
