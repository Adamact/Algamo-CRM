"""Per-job heartbeats (#105) for scheduled jobs:

    @job()
    @job_heartbeat("mail_sync", expected_interval_minutes=15)
    async def mail_sync(ctx: JobContext) -> None: ...

Each run records its start, success or failure (the exception class name only) in
`job_heartbeats`, which `crm ops-status` reads ("Försenad" after twice the interval). On
success it pings the job's external heartbeat URL from `HEARTBEAT_URLS`, so an external
monitor notices when a job stops running; a failed ping is logged and ignored. Jobs
register as their epics land: heartbeat (the first), mail_sync, token_refresh,
followup_due, retention_scan, daily_notifications.
"""

import functools
import logging
from collections.abc import Awaitable, Callable
from typing import Any

import httpx

from crm.core import clock
from crm.core.config import Settings
from crm.core.db import Database

logger = logging.getLogger("crm.worker.heartbeat")

PING_TIMEOUT_SECONDS = 5.0
JobFunction = Callable[..., Awaitable[Any]]

_STARTED = """
insert into job_heartbeats (job_name, expected_interval_minutes, last_started_at)
values (%(name)s, %(interval)s, %(now)s)
on conflict (job_name) do update
    set expected_interval_minutes = excluded.expected_interval_minutes,
        last_started_at = excluded.last_started_at
"""
_SUCCEEDED = """
insert into job_heartbeats (job_name, expected_interval_minutes, last_succeeded_at)
values (%(name)s, %(interval)s, %(now)s)
on conflict (job_name) do update
    set expected_interval_minutes = excluded.expected_interval_minutes,
        last_succeeded_at = excluded.last_succeeded_at,
        last_error_code = null
"""
_FAILED = """
insert into job_heartbeats
    (job_name, expected_interval_minutes, last_failed_at, last_error_code)
values (%(name)s, %(interval)s, %(now)s, %(error)s)
on conflict (job_name) do update
    set expected_interval_minutes = excluded.expected_interval_minutes,
        last_failed_at = excluded.last_failed_at,
        last_error_code = excluded.last_error_code
"""


async def _record(db: Database, query: str, params: dict[str, Any]) -> None:
    try:
        async with db.transaction() as conn:
            await conn.execute(query, params)
    except Exception:  # bookkeeping must never fail the job itself
        logger.warning("job heartbeat not recorded", extra={"job_name": params["name"]})


async def ping(settings: Settings, name: str, client: httpx.AsyncClient | None = None) -> None:
    """GET the job's external heartbeat URL, if one is configured."""
    url = settings.heartbeat_urls.get(name)
    if not url:
        return
    try:
        if client is not None:
            await client.get(url, timeout=PING_TIMEOUT_SECONDS)
        else:
            async with httpx.AsyncClient(timeout=PING_TIMEOUT_SECONDS) as own:
                await own.get(url)
    except httpx.HTTPError as error:
        logger.warning(
            "heartbeat ping failed", extra={"job_name": name, "error": type(error).__name__}
        )


def job_heartbeat(
    name: str, *, expected_interval_minutes: int
) -> Callable[[JobFunction], JobFunction]:
    def decorate(fn: JobFunction) -> JobFunction:
        @functools.wraps(fn)
        async def wrapper(ctx: dict[str, Any], *args: Any, **kwargs: Any) -> Any:
            db: Database | None = ctx.get("db")
            params: dict[str, Any] = {"name": name, "interval": expected_interval_minutes}
            if db is not None:
                await _record(db, _STARTED, {**params, "now": clock.now()})
            try:
                result = await fn(ctx, *args, **kwargs)
            except Exception as error:
                if db is not None:
                    failed = {**params, "now": clock.now(), "error": type(error).__name__}
                    await _record(db, _FAILED, failed)
                raise
            if db is not None:
                await _record(db, _SUCCEEDED, {**params, "now": clock.now()})
            settings: Settings | None = ctx.get("settings")
            if settings is not None:
                await ping(settings, name, ctx.get("heartbeat_http"))
            return result

        wrapper.crm_heartbeat = (name, expected_interval_minutes)  # type: ignore[attr-defined]
        return wrapper

    return decorate
