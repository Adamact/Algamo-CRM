"""One IMAP connection per mailbox (#126): the Redis lock shared by the poll, drafts and
the password test (crm.mail.imap.lock), without a Redis server."""

import asyncio
from typing import Any

import pytest

from crm.core.config import get_settings
from crm.mail.imap import client, lock
from crm.mail.imap.lock import MailboxBusy, lock_key, mailbox_lock, session_lock

ACCOUNT = "0b9a3f0e-1111-2222-3333-444455556666"


class FakeRedis:
    def __init__(self) -> None:
        self.values: dict[str, str] = {}
        self.ttl: dict[str, int | None] = {}

    async def set(self, key: str, value: str, nx: bool = False, ex: int | None = None) -> bool:
        if nx and key in self.values:
            return False
        self.values[key], self.ttl[key] = value, ex
        return True

    async def eval(self, _script: str, _keys: int, key: str, token: str) -> int:
        if self.values.get(key) == token:
            del self.values[key]
            return 1
        return 0


class DownRedis:
    async def set(self, *_args: Any, **_kwargs: Any) -> bool:
        raise ConnectionError("redis is down")


def test_the_lock_is_held_while_inside_and_released_after() -> None:
    redis = FakeRedis()

    async def run() -> None:
        async with mailbox_lock(redis, ACCOUNT):
            assert lock_key(ACCOUNT) in redis.values
            assert redis.ttl[lock_key(ACCOUNT)] == lock.LOCK_SECONDS
            with pytest.raises(MailboxBusy):
                async with mailbox_lock(redis, ACCOUNT):
                    pass
        assert redis.values == {}

    asyncio.run(run())


def test_an_error_inside_releases_the_lock() -> None:
    redis = FakeRedis()

    async def run() -> None:
        with pytest.raises(ValueError, match="fel"):
            async with mailbox_lock(redis, ACCOUNT):
                raise ValueError("fel")
        assert redis.values == {}

    asyncio.run(run())


def test_a_cancelled_holder_leaves_the_lock_to_expire() -> None:
    """arq's job timeout cancels the task, not the IMAP thread: the lock must outlive it."""
    redis = FakeRedis()

    async def holder() -> None:
        async with mailbox_lock(redis, ACCOUNT):
            await asyncio.sleep(10)

    async def run() -> None:
        task = asyncio.create_task(holder())
        await asyncio.sleep(0.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert lock_key(ACCOUNT) in redis.values

    asyncio.run(run())


def test_a_draft_waits_for_a_short_poll(monkeypatch: pytest.MonkeyPatch) -> None:
    redis = FakeRedis()
    monkeypatch.setattr(lock, "RETRY_SECONDS", 0.01)

    async def poll() -> None:
        async with mailbox_lock(redis, ACCOUNT):
            await asyncio.sleep(0.1)

    async def run() -> None:
        running = asyncio.create_task(poll())
        await asyncio.sleep(0.01)
        async with mailbox_lock(redis, ACCOUNT, wait=5):
            assert running.done()
        with pytest.raises(MailboxBusy):
            async with (
                mailbox_lock(redis, ACCOUNT, wait=0.05),
                mailbox_lock(redis, ACCOUNT, wait=0.05),
            ):
                pass

    asyncio.run(run())


def test_without_redis_a_draft_goes_ahead(monkeypatch: pytest.MonkeyPatch) -> None:
    """The poll needs Redis too: with Redis down no poll holds the mailbox."""
    entered: list[bool] = []

    class Queue:
        redis = DownRedis()

    monkeypatch.setattr("crm.worker.queue._default_queue", Queue())

    async def run() -> None:
        async with session_lock(get_settings(), ACCOUNT):
            entered.append(True)

    asyncio.run(run())
    assert entered == [True]


def test_every_session_ends_before_the_lock_expires() -> None:
    """The name lookup and the poll's session; a draft's lookup and two sessions."""
    assert client.TIMEOUT_SECONDS + client.POLL_SESSION_SECONDS < lock.LOCK_SECONDS
    assert 2 * (client.TIMEOUT_SECONDS + client.SESSION_SECONDS) < lock.LOCK_SECONDS
