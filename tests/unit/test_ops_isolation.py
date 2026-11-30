"""`crm ops-check-isolation` (#106) with fake Postgres and Redis, and the hardening file's
cluster-wide settings (applied on the server, not in the shared test cluster)."""

import re
from pathlib import Path
from typing import Any

import psycopg
import pytest
from redis.exceptions import NoPermissionError

from crm.core.config import get_settings
from crm.ops.isolation import run_checks

HARDENING = Path(__file__).resolve().parents[2] / "deploy" / "postgres" / "hardening.sql"


class FakeCursor:
    def __init__(self, row: tuple[Any, ...]) -> None:
        self.row = row

    async def fetchone(self) -> tuple[Any, ...]:
        return self.row


class FakeConn:
    def __init__(self, role: tuple[Any, ...], timeouts: str) -> None:
        self.role, self.timeouts = role, timeouts

    async def __aenter__(self) -> "FakeConn":
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None

    async def execute(self, query: str) -> FakeCursor:
        return FakeCursor(self.role if query.startswith("select") else (self.timeouts,))


def connect_factory(*, role: tuple[Any, ...], timeouts: str, other_refused: bool):
    async def connect(conninfo: str) -> FakeConn:
        if "dbname=postgres" in conninfo and other_refused:
            raise psycopg.OperationalError("permission denied for database postgres")
        return FakeConn(role, timeouts)

    return connect


class FakeRedis:
    def __init__(self, *, acl: bool) -> None:
        self.acl = acl
        self.commands: list[tuple[str, ...]] = []

    async def execute_command(self, *args: str) -> str:
        self.commands.append(args)
        if self.acl and args[0] in ("FLUSHALL", "CONFIG"):
            raise NoPermissionError("NOPERM this user has no permissions to run the command")
        return "QUEUED" if args[0] == "FLUSHALL" else "OK"

    async def aclose(self) -> None:
        pass


async def _run(**kwargs: Any) -> dict[str, bool]:
    redis = kwargs.pop("redis")
    checks = await run_checks(
        get_settings(), connect=connect_factory(**kwargs), redis_factory=lambda url: redis
    )
    return {c.name: c.ok for c in checks}


async def test_a_hardened_setup_passes_every_check() -> None:
    results = await _run(
        role=(False, False, 30), timeouts="15s", other_refused=True, redis=FakeRedis(acl=True)
    )
    assert all(results.values()), results
    assert len(results) == 9


async def test_an_unhardened_setup_fails_every_check() -> None:
    redis = FakeRedis(acl=False)
    results = await _run(role=(True, True, -1), timeouts="0", other_refused=False, redis=redis)
    assert not any(results.values()), results
    # FLUSHALL was only queued inside MULTI and the transaction discarded: nothing flushed.
    assert redis.commands[:3] == [("MULTI",), ("FLUSHALL",), ("DISCARD",)]


def test_hardening_sets_connection_limits_and_timeouts() -> None:
    text = HARDENING.read_text(encoding="utf-8")
    limits = dict(re.findall(r"^ALTER ROLE (\w+) CONNECTION LIMIT (\d+);", text, re.M))
    assert limits == {"crm_owner": "5", "crm_app": "30", "crm_readonly": "3", "crm_backup": "2"}
    settings = dict(re.findall(r"^ALTER ROLE crm_app SET (\w+) = '(\w+)';", text, re.M))
    assert settings == {
        "statement_timeout": "15s",
        "idle_in_transaction_session_timeout": "30s",
        "lock_timeout": "5s",
    }


def test_hardening_never_grants_pg_read_all_data_and_has_no_passwords() -> None:
    text = HARDENING.read_text(encoding="utf-8")
    assert not re.search(r"GRANT\s+pg_read_all_data", text, re.I)
    assert not re.search(r"PASSWORD\s+'", text, re.I)


@pytest.mark.parametrize("worker_cap", [4])
def test_pools_stay_below_the_app_role_limit(worker_cap: int) -> None:
    from crm.worker.main import WORKER_POOL_MAX_SIZE

    assert worker_cap == WORKER_POOL_MAX_SIZE
    assert get_settings().database_pool_max_size + WORKER_POOL_MAX_SIZE < 30
