"""The arq worker process (`crm worker`, systemd unit `crm-worker.service` in #12).

`worker_settings()` is the arq WorkerSettings, built from `get_settings()`. Startup opens the
psycopg pool and runs the role guard (refuses superuser / BYPASSRLS roles, like the API);
shutdown closes it. On SIGTERM (and Ctrl+C) the worker stops picking jobs, lets running jobs
finish for up to 30 s, then cancels the rest, which arq puts back on the queue.
"""

import asyncio
import logging
import signal
import sys
from collections.abc import Sequence
from typing import Any
from zoneinfo import ZoneInfo

from arq.connections import RedisSettings
from arq.cron import CronJob
from arq.worker import Worker, func

from crm.core.config import Settings, get_settings
from crm.core.db import Database
from crm.core.logging import configure_logging
from crm.security.keyring import check_keyring_at_startup
from crm.worker.job import JobContext, RegisteredJob, spec_of
from crm.worker.jobs import CRON_JOBS, FUNCTIONS
from crm.worker.keys import QUEUE_NAME

logger = logging.getLogger("crm.worker")

TIMEZONE = ZoneInfo("Europe/Stockholm")
MAX_JOBS = 5
JOB_TIMEOUT_SECONDS = 300
MAX_TRIES = 5
KEEP_RESULT_SECONDS = 3600
SHUTDOWN_GRACE_SECONDS = 30
# The worker runs at most MAX_JOBS (5) jobs at once; 4 connections keep it well inside
# crm_app's connection limit next to the API's pool (#106).
WORKER_POOL_MAX_SIZE = 4


def redis_settings(settings: Settings) -> RedisSettings:
    # from_dsn honours ACL usernames, passwords and DB numbers in REDIS_URL.
    return RedisSettings.from_dsn(settings.redis_url.get_secret_value())


async def startup(ctx: JobContext) -> None:
    settings: Settings = ctx["settings"]
    # Production and staging refuse to start without valid TOKEN_ENCRYPTION_KEYS (#108).
    check_keyring_at_startup(settings)
    db = Database(
        settings.database_url.get_secret_value(),
        max_size=min(settings.database_pool_max_size, WORKER_POOL_MAX_SIZE),
    )
    # Raises UnsafeDatabaseRole for a superuser or BYPASSRLS role: the worker refuses to start.
    await db.open()
    ctx["db"] = db
    logger.info("worker started", extra={"queue": ctx.get("queue_name", QUEUE_NAME)})


async def shutdown(ctx: JobContext) -> None:
    db: Database | None = ctx.pop("db", None)
    if db is not None:
        await db.close()
    logger.info("worker stopped")


def _arq_function(fn: RegisteredJob) -> Any:
    spec = spec_of(fn)
    return func(
        fn,
        name=spec.name,
        max_tries=spec.max_tries,
        timeout=spec.timeout_seconds,
        # None keeps the worker default; 0 stores no result, which frees a fixed job id.
        keep_result=0 if spec.repeatable else None,
    )


def worker_settings(
    settings: Settings | None = None,
    *,
    queue_name: str = QUEUE_NAME,
    functions: Sequence[RegisteredJob] | None = None,
    cron_jobs: Sequence[CronJob] | None = None,
    ctx: JobContext | None = None,
) -> dict[str, Any]:
    """arq WorkerSettings as keyword arguments for `arq.worker.Worker`."""
    settings = settings or get_settings()
    return {
        "functions": [_arq_function(fn) for fn in (FUNCTIONS if functions is None else functions)],
        "cron_jobs": list(CRON_JOBS if cron_jobs is None else cron_jobs),
        "redis_settings": redis_settings(settings),
        "queue_name": queue_name,
        "max_jobs": MAX_JOBS,
        "job_timeout": JOB_TIMEOUT_SECONDS,
        "max_tries": MAX_TRIES,
        "keep_result": KEEP_RESULT_SECONDS,
        "timezone": TIMEZONE,
        "on_startup": startup,
        "on_shutdown": shutdown,
        # Graceful shutdown: stop picking jobs, wait up to 30 s, then cancel (arq requeues).
        "handle_signals": True,
        "job_completion_wait": SHUTDOWN_GRACE_SECONDS,
        "retry_jobs": True,
        "ctx": {"settings": settings, "queue_name": queue_name, **(ctx or {})},
    }


def build_worker(settings: Settings | None = None, **overrides: Any) -> Worker:
    """A Worker for the current event loop. Tests pass e.g. `burst=True`, `poll_delay=0.05`
    and their own `queue_name`, `functions`, `cron_jobs` and `ctx`."""
    keys = ("queue_name", "functions", "cron_jobs", "ctx")
    selected = {k: overrides.pop(k) for k in keys if k in overrides}
    kwargs = worker_settings(settings, **selected)
    kwargs.update(overrides)
    return Worker(**kwargs)


def run(settings: Settings | None = None) -> int:
    """Run the worker until SIGTERM / Ctrl+C. Used by `crm worker`."""
    settings = settings or get_settings()
    # arq logs arrows (→ ←) and job arguments may hold å/ä/ö; a cp1252 console or pipe on
    # Windows cannot encode them. Escape instead of dropping the log line.
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(errors="backslashreplace")
    configure_logging(settings)
    # psycopg's async mode cannot use Windows' default ProactorEventLoop.
    loop = asyncio.SelectorEventLoop() if sys.platform == "win32" else asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    worker = build_worker(settings)
    if sys.platform == "win32":
        # asyncio cannot install signal handlers on Windows; route Ctrl+C to arq's graceful
        # shutdown instead of a KeyboardInterrupt in the middle of a job.
        def _on_sigint(_signum: int, _frame: object) -> None:
            loop.call_soon_threadsafe(worker.handle_sig_wait_for_completion, signal.SIGINT)

        signal.signal(signal.SIGINT, _on_sigint)
    try:
        worker.run()
    finally:
        loop.close()
    return 0
