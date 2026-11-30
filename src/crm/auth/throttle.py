"""Login throttling: too many failures for one email or from one IP -> 429.

Emails and IPs are stored only as keyed hashes (HMAC-SHA256 with SESSION_SECRET), never in
plaintext. Rows older than 24 hours are deleted lazily on insert (and by the worker's
periodic cleanup once #14 lands).
"""

import hashlib
import hmac
from datetime import timedelta

from crm.auth.sessions import Connection
from crm.core import clock
from crm.core.config import Settings

WINDOW = timedelta(minutes=15)
MAX_FAILURES_PER_EMAIL = 10
MAX_FAILURES_PER_IP = 30
RETENTION = timedelta(hours=24)


def _keyed_hash(settings: Settings, kind: str, value: str) -> bytes:
    key = settings.session_secret.get_secret_value().encode()
    return hmac.new(key, f"{kind}:{value}".encode(), hashlib.sha256).digest()


def email_hash(settings: Settings, normalized_email: str) -> bytes:
    return _keyed_hash(settings, "email", normalized_email)


def ip_hash(settings: Settings, ip: str) -> bytes:
    return _keyed_hash(settings, "ip", ip)


async def is_throttled(
    conn: Connection, settings: Settings, normalized_email: str, ip: str
) -> bool:
    """True when the email has 10 or the IP 30 failures within the last 15 minutes, so
    the next attempt (the 11th / 31st) is refused."""
    since = clock.now() - WINDOW
    cur = await conn.execute(
        """
        select
            count(*) filter (where email_hash = %(email)s) as by_email,
            count(*) filter (where ip_hash = %(ip)s) as by_ip
        from auth_login_failures
        where created_at > %(since)s and (email_hash = %(email)s or ip_hash = %(ip)s)
        """,
        {
            "email": email_hash(settings, normalized_email),
            "ip": ip_hash(settings, ip),
            "since": since,
        },
    )
    row = await cur.fetchone()
    if row is None:  # an aggregate always returns one row
        return False
    return bool(row["by_email"] >= MAX_FAILURES_PER_EMAIL or row["by_ip"] >= MAX_FAILURES_PER_IP)


async def record_failure(
    conn: Connection, settings: Settings, normalized_email: str, ip: str
) -> None:
    now = clock.now()
    await conn.execute("delete from auth_login_failures where created_at < %s", (now - RETENTION,))
    await conn.execute(
        "insert into auth_login_failures (email_hash, ip_hash, created_at) values (%s, %s, %s)",
        (email_hash(settings, normalized_email), ip_hash(settings, ip), now),
    )
