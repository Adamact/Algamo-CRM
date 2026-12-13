"""One IMAP connection per mailbox at a time (#126): a Redis lock around every session.

    async with mailbox_lock(redis, mail_account_id):            # the poll: never waits
        ...
    async with session_lock(settings, mail_account_id):         # a draft, a password test
        ...

Mail hosts limit connections per account, so the poll, a draft and the password test of
one mailbox never talk to its server at the same time. The lock is `crm:imap:lock:<id>`
(SET NX with an expiry, released only by its holder's token).

- `mailbox_lock` takes it or raises `MailboxBusy`; with `wait` it tries again for that
  long first (a draft waits for a running poll rather than failing at once).
- **It outlives the IMAP session.** The session runs in a worker thread that a cancelled
  task cannot stop (arq's job timeout). So a cancelled holder never releases the lock: it
  expires after `LOCK_SECONDS`, and every session ends long before that, because its
  watchdog shuts the socket at the session's budget (crm.mail.imap.client: the poll's
  `POLL_SESSION_SECONDS` plus the 30 s name lookup stays under `LOCK_SECONDS`).
- `session_lock` is for code without the worker's Redis (the API, the batch job): the API
  process's queue connection, else a short-lived one. If Redis cannot be reached it goes
  ahead without the lock, with a warning: the poll needs that Redis too, so no poll holds
  the mailbox then, and a draft is not refused because Redis is down.
"""

import asyncio
import logging
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from typing import Any
from uuid import UUID

from crm.core.config import Settings

logger = logging.getLogger("crm.mail.imap.lock")

LOCK_SECONDS = 300
# How long a draft or a password test waits for a running poll.
WAIT_SECONDS = 15.0
RETRY_SECONDS = 0.25
REDIS_TIMEOUT_SECONDS = 1.0
_RELEASE = (
    "if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('del', KEYS[1])"
    " else return 0 end"
)


class MailboxBusy(Exception):
    """Another session holds the mailbox."""


def lock_key(mail_account_id: UUID | str) -> str:
    return f"crm:imap:lock:{mail_account_id}"


async def _acquire(redis: Any, key: str, token: str, wait: float) -> None:
    deadline = time.monotonic() + wait
    while not await redis.set(key, token, nx=True, ex=LOCK_SECONDS):
        if time.monotonic() >= deadline:
            raise MailboxBusy
        await asyncio.sleep(RETRY_SECONDS)


async def _release(redis: Any, key: str, token: str) -> None:
    try:
        await redis.eval(_RELEASE, 1, key, token)
    except Exception:  # the lock expires by itself
        logger.warning("imap lock release failed")


@asynccontextmanager
async def _held(redis: Any, key: str, token: str) -> AsyncIterator[None]:
    try:
        yield
    except asyncio.CancelledError:
        # The IMAP thread may still be running: the lock expires after it has ended.
        raise
    except BaseException:
        await _release(redis, key, token)
        raise
    else:
        await _release(redis, key, token)


@asynccontextmanager
async def mailbox_lock(
    redis: Any, mail_account_id: UUID | str, *, wait: float = 0.0
) -> AsyncIterator[None]:
    """Hold the mailbox (see the module docstring). Raises MailboxBusy."""
    key, token = lock_key(mail_account_id), uuid.uuid4().hex
    await _acquire(redis, key, token, wait)
    async with _held(redis, key, token):
        yield


@asynccontextmanager
async def _redis(settings: Settings) -> AsyncIterator[Any]:
    from crm.worker.queue import default_queue

    queue = default_queue()
    if queue is not None and queue.redis is not None:
        yield queue.redis
        return
    from redis.asyncio import Redis

    client = Redis.from_url(
        settings.redis_url.get_secret_value(),
        socket_connect_timeout=REDIS_TIMEOUT_SECONDS,
        socket_timeout=REDIS_TIMEOUT_SECONDS,
    )
    try:
        yield client
    finally:
        with suppress(Exception):
            await client.aclose()


@asynccontextmanager
async def session_lock(
    settings: Settings, mail_account_id: UUID | str, *, wait: float | None = None
) -> AsyncIterator[None]:
    """`mailbox_lock` for the API and the batch job: waits `WAIT_SECONDS` for a running
    poll, then raises MailboxBusy; goes ahead without a lock when Redis is down."""
    key, token = lock_key(mail_account_id), uuid.uuid4().hex
    async with _redis(settings) as redis:
        acquired = True
        try:
            await _acquire(redis, key, token, WAIT_SECONDS if wait is None else wait)
        except MailboxBusy:
            raise
        except Exception:
            logger.warning("imap lock unavailable: redis cannot be reached")
            acquired = False
        if not acquired:
            yield
            return
        async with _held(redis, key, token):
            yield
