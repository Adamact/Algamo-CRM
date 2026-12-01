"""Enqueueing jobs from the API (and `crm enqueue`), and reading the worker heartbeat.

One `JobQueue` per API process: created by the app factory, opened in the FastAPI lifespan.
Opening does not connect, so the API starts even when Redis is down; `enqueue` then raises
`QueueUnavailable` and `/api/health` reports the worker as `unknown`.

    queue: Annotated[JobQueue, Depends(get_queue)]
    await queue.enqueue(
        "mail_sync", org_id=org.id, mailbox_id=box.id, _job_id=f"mail_sync:{box.id}"
    )

Job arguments are **ids only** (uuids, ints, bools, short strings without `@`), so Redis
never holds names, email addresses or message bodies.
"""

import asyncio
import logging
from datetime import timedelta
from typing import Any, Literal
from uuid import UUID

from arq.connections import ArqRedis
from fastapi import Request
from redis.asyncio import ConnectionPool

from crm.core import clock
from crm.worker.job import JobArgumentError
from crm.worker.jobs import get_job
from crm.worker.keys import HEARTBEAT_KEY, QUEUE_NAME

logger = logging.getLogger("crm.worker.queue")

WorkerStatus = Literal["ok", "stale", "unknown"]

STALE_AFTER_SECONDS = 180.0
REDIS_TIMEOUT_SECONDS = 1.0
MAX_ARG_LENGTH = 200

_ALLOWED_TYPES = (bool, int, UUID, str)


class QueueUnavailable(RuntimeError):
    """The job queue is not open or Redis cannot be reached."""


def _check_value(key: str, value: object) -> object:
    if value is None:
        return None
    if not isinstance(value, _ALLOWED_TYPES):
        raise JobArgumentError(f"job argument {key!r} must be an id, not {type(value).__name__}")
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, str) and (len(value) > MAX_ARG_LENGTH or "@" in value):
        raise JobArgumentError(f"job argument {key!r} must be an id (ids only, no personal data)")
    return value


def job_arguments(
    job_name: str, org_id: UUID | str | None, kwargs: dict[str, Any]
) -> dict[str, Any]:
    """Validate a job call against the registry and the ids-only rule."""
    spec = get_job(job_name)
    if spec.org_scoped and org_id is None:
        raise JobArgumentError(f"job {job_name} is org-scoped and needs org_id")
    if not spec.org_scoped and org_id is not None:
        raise JobArgumentError(f"job {job_name} is not org-scoped; do not pass org_id")
    arguments: dict[str, Any] = {}
    for key, value in kwargs.items():
        if key.startswith("_"):
            raise JobArgumentError(f"job argument names may not start with '_': {key!r}")
        arguments[key] = _check_value(key, value)
    if org_id is not None:
        arguments["org_id"] = _check_value("org_id", org_id)
    return arguments


class JobQueue:
    def __init__(
        self,
        redis_url: str,
        *,
        queue_name: str = QUEUE_NAME,
        heartbeat_key: str = HEARTBEAT_KEY,
    ) -> None:
        self._redis_url = redis_url
        self.queue_name = queue_name
        self.heartbeat_key = heartbeat_key
        self.redis: ArqRedis | None = None

    async def open(self) -> None:
        """Create the shared connection pool. Connects lazily, so it never blocks startup."""
        if self.redis is not None:
            return
        pool = ConnectionPool.from_url(
            self._redis_url,
            socket_connect_timeout=REDIS_TIMEOUT_SECONDS,
            socket_timeout=REDIS_TIMEOUT_SECONDS,
        )
        self.redis = ArqRedis(pool, default_queue_name=self.queue_name)

    async def close(self) -> None:
        if self.redis is not None:
            await self.redis.aclose(close_connection_pool=True)
            self.redis = None

    async def enqueue(
        self,
        job_name: str,
        *,
        org_id: UUID | str | None,
        _job_id: str | None = None,
        _defer_by: timedelta | float | None = None,
        **kwargs: Any,
    ) -> str | None:
        """Enqueue a registered job. Returns its job id, or None if `_job_id` is already queued,
        running or finished within the result retention (deduplication)."""
        arguments = job_arguments(job_name, org_id, kwargs)
        if self.redis is None:
            raise QueueUnavailable("job queue is not open")
        job = await self.redis.enqueue_job(
            job_name,
            _job_id=_job_id,
            _queue_name=self.queue_name,
            _defer_by=_defer_by,
            **arguments,
        )
        return None if job is None else job.job_id

    async def ping(self) -> bool:
        """Whether Redis answers PING within the timeout. Never raises."""
        if self.redis is None:
            return False
        try:
            async with asyncio.timeout(REDIS_TIMEOUT_SECONDS):
                return bool(await self.redis.ping())
        except Exception:
            logger.warning("redis did not answer the health check")
            return False

    async def worker_status(self) -> WorkerStatus:
        """`ok` if the heartbeat is younger than 3 minutes, `stale` if older, `unknown` if
        there is no heartbeat or Redis cannot be reached. Never raises."""
        if self.redis is None:
            return "unknown"
        try:
            async with asyncio.timeout(REDIS_TIMEOUT_SECONDS):
                raw = await self.redis.get(self.heartbeat_key)
        except Exception:
            logger.warning("could not read the worker heartbeat")
            return "unknown"
        if raw is None:
            return "unknown"
        try:
            beat = float(raw)
        except ValueError:
            return "unknown"
        age = clock.now().timestamp() - beat
        return "ok" if age < STALE_AFTER_SECONDS else "stale"


def get_queue(request: Request) -> JobQueue:
    """FastAPI dependency: `queue: Annotated[JobQueue, Depends(get_queue)]`."""
    queue: JobQueue = request.app.state.queue
    return queue


# The API process's queue, for code without a request (domain-event handlers, #79). Set by
# the app's lifespan; None in the worker, the CLI and tests that do not set one.
_default_queue: JobQueue | None = None


def set_default_queue(queue: JobQueue | None) -> None:
    global _default_queue
    _default_queue = queue


def default_queue() -> JobQueue | None:
    return _default_queue
