"""Login throttling (#8, hardened in #107): stops password guessing without locking out a
whole office behind one NAT address.

- **Per account:** the key is an HMAC (with SESSION_SECRET) of the normalized email. Five
  failures within 15 minutes lock the key for 15 minutes; each further lockout within
  24 hours doubles that, up to 4 hours. Unknown addresses are locked exactly like real
  ones, so the answer never reveals whether an account exists. A successful sign-in
  clears the account's failures and lockouts.
- **Per IP prefix** (/24 IPv4, /48 IPv6): 50 failures within 15 minutes, generous for
  shared campus and office NAT; the account lock is the real protection.

Emails and IPs are stored only as keyed hashes, never in plaintext. Failure rows older
than 24 hours are deleted lazily on insert and by the worker's cleanup (#14). The state
lives in Postgres, not Redis: signing in must keep working when Redis is down. Every lock
writes `auth.login_throttled` to the audit log with the email HMAC and IP prefix only.
"""

import hashlib
import hmac
import math
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from psycopg.types.json import Jsonb

from crm.audit.ip import truncate_ip
from crm.auth.sessions import Connection
from crm.core import clock
from crm.core.config import Settings
from crm.core.logging import request_id_var

WINDOW = timedelta(minutes=15)
MAX_FAILURES_PER_ACCOUNT = 5
LOCK_BASE = timedelta(minutes=15)
LOCK_MAX = timedelta(hours=4)
# A lockout older than this no longer doubles the next one.
LOCKOUT_MEMORY = timedelta(hours=24)
MAX_FAILURES_PER_IP_PREFIX = 50
RETENTION = timedelta(hours=24)


def _keyed_hash(settings: Settings, kind: str, value: str) -> bytes:
    key = settings.session_secret.get_secret_value().encode()
    return hmac.new(key, f"{kind}:{value}".encode(), hashlib.sha256).digest()


def email_hash(settings: Settings, normalized_email: str) -> bytes:
    return _keyed_hash(settings, "email", normalized_email)


def ip_prefix(ip: str) -> str:
    """The /24 or /48 network of an address; anything else (a test client) as it is."""
    return truncate_ip(ip) or ip


def ip_hash(settings: Settings, ip: str) -> bytes:
    return _keyed_hash(settings, "ip", ip_prefix(ip))


def lock_duration(lockouts: int) -> timedelta:
    """15 min for the first lockout, then doubling, at most 4 h."""
    return min(LOCK_BASE * (2 ** max(lockouts - 1, 0)), LOCK_MAX)


@dataclass(frozen=True)
class Throttled:
    reason: Literal["account", "ip"]
    retry_after: timedelta

    @property
    def minutes(self) -> int:
        """Whole minutes to wait, at least 1 (for the message)."""
        return max(1, math.ceil(self.retry_after.total_seconds() / 60))


async def check(
    conn: Connection, settings: Settings, normalized_email: str, ip: str
) -> Throttled | None:
    """Whether a sign-in attempt must be refused now (before the password is checked)."""
    now = clock.now()
    cur = await conn.execute(
        "select locked_until from auth_login_locks where email_hash = %s",
        (email_hash(settings, normalized_email),),
    )
    lock = await cur.fetchone()
    if lock and lock["locked_until"] and lock["locked_until"] > now:
        return Throttled("account", lock["locked_until"] - now)

    cur = await conn.execute(
        "select count(*) as n, min(created_at) as oldest from auth_login_failures"
        " where ip_hash = %s and created_at > %s",
        (ip_hash(settings, ip), now - WINDOW),
    )
    row = await cur.fetchone()
    if row and row["n"] >= MAX_FAILURES_PER_IP_PREFIX:
        return Throttled("ip", row["oldest"] + WINDOW - now)
    return None


async def begin_attempt(
    conn: Connection, settings: Settings, normalized_email: str, ip: str
) -> tuple[Throttled | None, Throttled | None]:
    """Check, then count the attempt **before** the password is verified; returns
    (refused, lock_started).

    Checking and counting in one step, serialized per account with a transaction-level
    advisory lock, means N parallel guesses cannot all pass `check` before any of them is
    counted (security review 2026-12-06, finding 5). A successful sign-in removes the
    counted attempt again in `record_success`. The password check itself runs outside the
    lock, so a burst against one address never holds database connections.
    """
    key = email_hash(settings, normalized_email)
    await conn.execute(
        "select pg_advisory_xact_lock(%s)", (int.from_bytes(key[:8], "big", signed=True),)
    )
    refused = await check(conn, settings, normalized_email, ip)
    if refused is not None:
        return refused, None
    return None, await record_failure(conn, settings, normalized_email, ip)


async def is_throttled(
    conn: Connection, settings: Settings, normalized_email: str, ip: str
) -> bool:
    return await check(conn, settings, normalized_email, ip) is not None


async def _audit(
    conn: Connection,
    settings: Settings,
    kind: str,
    normalized_email: str | None,
    ip: str,
    minutes: int,
) -> None:
    metadata = {
        "kind": kind,
        "email_hmac": email_hash(settings, normalized_email).hex() if normalized_email else None,
        "ip_prefix": truncate_ip(ip),
        "minutes": minutes,
    }
    await conn.execute(
        "select crm_insert_platform_audit(null, 'system', 'auth.login_throttled', null, null,"
        " null, 'denied', %s, %s, %s, null)",
        (request_id_var.get(), Jsonb(metadata), truncate_ip(ip)),
    )


async def record_failure(
    conn: Connection, settings: Settings, normalized_email: str, ip: str
) -> Throttled | None:
    """Count a failed attempt; returns the lock it started, if any."""
    now = clock.now()
    key = email_hash(settings, normalized_email)
    await conn.execute("delete from auth_login_failures where created_at < %s", (now - RETENTION,))
    await conn.execute(
        "insert into auth_login_failures (email_hash, ip_hash, created_at) values (%s, %s, %s)",
        (key, ip_hash(settings, ip), now),
    )

    cur = await conn.execute(
        "select lockouts, locked_until, updated_at from auth_login_locks"
        " where email_hash = %s for update",
        (key,),
    )
    lock = await cur.fetchone()
    # Failures before the end of the previous lock were already punished.
    since: datetime = now - WINDOW
    if lock and lock["locked_until"] and lock["locked_until"] > since:
        since = lock["locked_until"]
    cur = await conn.execute(
        "select count(*) as n from auth_login_failures where email_hash = %s and created_at > %s",
        (key, since),
    )
    row = await cur.fetchone()
    failures = row["n"] if row else 0

    started: Throttled | None = None
    if failures >= MAX_FAILURES_PER_ACCOUNT:
        recent = lock is not None and lock["updated_at"] > now - LOCKOUT_MEMORY
        lockouts = (lock["lockouts"] if lock and recent else 0) + 1
        duration = lock_duration(lockouts)
        await conn.execute(
            """
            insert into auth_login_locks (email_hash, lockouts, locked_until, updated_at)
            values (%s, %s, %s, %s)
            on conflict (email_hash) do update
                set lockouts = excluded.lockouts, locked_until = excluded.locked_until,
                    updated_at = excluded.updated_at
            """,
            (key, lockouts, now + duration, now),
        )
        started = Throttled("account", duration)
        await _audit(conn, settings, "account", normalized_email, ip, started.minutes)

    cur = await conn.execute(
        "select count(*) as n from auth_login_failures where ip_hash = %s and created_at > %s",
        (ip_hash(settings, ip), now - WINDOW),
    )
    row = await cur.fetchone()
    if row and row["n"] == MAX_FAILURES_PER_IP_PREFIX:
        # Audited once, when the prefix reaches the limit.
        await _audit(conn, settings, "ip", None, ip, math.ceil(WINDOW.total_seconds() / 60))
        started = started or Throttled("ip", WINDOW)
    return started


async def record_success(conn: Connection, settings: Settings, normalized_email: str) -> None:
    """A successful sign-in resets the account's failures and lockouts."""
    key = email_hash(settings, normalized_email)
    await conn.execute("delete from auth_login_failures where email_hash = %s", (key,))
    await conn.execute("delete from auth_login_locks where email_hash = %s", (key,))
