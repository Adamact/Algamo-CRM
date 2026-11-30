"""Server-side sessions.

- The token is `secrets.token_urlsafe(32)`; only its SHA-256 is stored (`token_hash`).
- Absolute lifetime 30 days, idle timeout 7 days, `last_seen_at` written at most every
  5 minutes.
- Every login gets a new token (no session fixation). `create_session` is the single
  entry point for password, Microsoft (#7) and test login.
"""

import hashlib
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID

import psycopg
from psycopg.rows import DictRow
from starlette.responses import Response

from crm.core import clock
from crm.core.config import Settings

AuthMethod = Literal["password", "microsoft", "test"]
Connection = psycopg.AsyncConnection[DictRow]

ABSOLUTE_LIFETIME = timedelta(days=30)
IDLE_TIMEOUT = timedelta(days=7)
TOUCH_INTERVAL = timedelta(minutes=5)
USER_AGENT_MAX = 200

SECURE_COOKIE_NAME = "__Host-crm_session"
DEV_COOKIE_NAME = "crm_session"


def uses_secure_cookie(settings: Settings) -> bool:
    return settings.app_env in ("staging", "production")


def cookie_name(settings: Settings) -> str:
    """`__Host-` prefixed (Secure, Path=/, no Domain) on staging and production, so no
    other subdomain of algamo.se can set or read the cookie."""
    return SECURE_COOKIE_NAME if uses_secure_cookie(settings) else DEV_COOKIE_NAME


def hash_token(token: str) -> bytes:
    return hashlib.sha256(token.encode("ascii", errors="replace")).digest()


def set_session_cookie(response: Response, settings: Settings, token: str) -> None:
    response.set_cookie(
        cookie_name(settings),
        token,
        max_age=int(ABSOLUTE_LIFETIME.total_seconds()),
        path="/",
        secure=uses_secure_cookie(settings),
        httponly=True,
        samesite="lax",
    )


def clear_session_cookie(response: Response, settings: Settings) -> None:
    response.delete_cookie(
        cookie_name(settings),
        path="/",
        secure=uses_secure_cookie(settings),
        httponly=True,
        samesite="lax",
    )


async def create_session(
    conn: Connection,
    user_id: UUID,
    auth_method: AuthMethod,
    *,
    user_agent: str | None = None,
) -> str:
    """Create a session and return the plaintext token (for the cookie only)."""
    token = secrets.token_urlsafe(32)
    now = clock.now()
    await conn.execute(
        """
        insert into user_sessions
            (user_id, token_hash, auth_method, created_at, last_seen_at, expires_at, user_agent)
        values (%s, %s, %s, %s, %s, %s, %s)
        """,
        (
            user_id,
            hash_token(token),
            auth_method,
            now,
            now,
            now + ABSOLUTE_LIFETIME,
            user_agent[:USER_AGENT_MAX] if user_agent else None,
        ),
    )
    return token


@dataclass(frozen=True)
class SessionRow:
    session_id: UUID
    user_id: UUID
    email: str
    display_name: str
    locale: str
    is_active: bool
    expires_at: datetime
    last_seen_at: datetime
    revoked_at: datetime | None


async def find_session(conn: Connection, token: str) -> SessionRow | None:
    """One indexed lookup joining the session and its user."""
    cur = await conn.execute(
        """
        select s.id as session_id, s.expires_at, s.last_seen_at, s.revoked_at,
               u.id as user_id, u.email, u.display_name, u.locale, u.is_active
        from user_sessions s
        join users u on u.id = s.user_id
        where s.token_hash = %s
        """,
        (hash_token(token),),
    )
    row = await cur.fetchone()
    return SessionRow(**row) if row else None


def is_session_valid(row: SessionRow, now: datetime) -> bool:
    return (
        row.revoked_at is None and now < row.expires_at and now - row.last_seen_at <= IDLE_TIMEOUT
    )


async def touch_session(conn: Connection, row: SessionRow, now: datetime) -> None:
    """Record activity, at most once per TOUCH_INTERVAL."""
    if now - row.last_seen_at >= TOUCH_INTERVAL:
        await conn.execute(
            "update user_sessions set last_seen_at = %s where id = %s", (now, row.session_id)
        )


async def revoke_session(conn: Connection, session_id: UUID) -> None:
    await conn.execute(
        "update user_sessions set revoked_at = %s where id = %s and revoked_at is null",
        (clock.now(), session_id),
    )


async def revoke_user_sessions(conn: Connection, user_id: UUID) -> int:
    """Revoke every active session of a user; their next request returns 401.

    The tenancy epic calls this when a member is deactivated.
    """
    cur = await conn.execute(
        "update user_sessions set revoked_at = %s where user_id = %s and revoked_at is null",
        (clock.now(), user_id),
    )
    return cur.rowcount
