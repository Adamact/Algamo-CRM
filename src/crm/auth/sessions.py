"""Server-side sessions.

- The token is `secrets.token_urlsafe(32)`; only its SHA-256 is stored (`token_hash`).
- Absolute lifetime 30 days, idle timeout 7 days, `last_seen_at` written at most every
  5 minutes.
- Every login gets a new token (no session fixation). `create_session` is the single
  entry point for password, Microsoft (#7), Google (#124), invitation (#25) and test
  login.
- Each session keeps the browser's user agent and the client's IP prefix (/24 or /48,
  never the full address) for "Aktiva sessioner" (#107); every revocation has a reason.
- `last_seen_at` is written by `require_user` in its own short transaction, never in a
  request's main transaction (a read-only request holds no lock on user_sessions).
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

from crm.audit.ip import truncate_ip
from crm.core import clock
from crm.core.config import Settings

AuthMethod = Literal["password", "microsoft", "google", "test"]
RevokedReason = Literal[
    "logout", "self", "self_others", "password_changed", "operator", "deactivated"
]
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
    ip: str | None = None,
) -> str:
    """Create a session and return the plaintext token (for the cookie only)."""
    token = secrets.token_urlsafe(32)
    now = clock.now()
    await conn.execute(
        """
        insert into user_sessions
            (user_id, token_hash, auth_method, created_at, last_seen_at, expires_at, user_agent,
             ip_prefix)
        values (%s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            user_id,
            hash_token(token),
            auth_method,
            now,
            now,
            now + ABSOLUTE_LIFETIME,
            user_agent[:USER_AGENT_MAX] if user_agent else None,
            truncate_ip(ip),
        ),
    )
    return token


@dataclass(frozen=True)
class SessionRow:
    session_id: UUID
    user_id: UUID
    email: str
    display_name: str
    locale: str | None  # the user's own choice (#134); None: the org default
    ui_font: str
    is_active: bool
    expires_at: datetime
    last_seen_at: datetime
    revoked_at: datetime | None


async def find_session(conn: Connection, token: str) -> SessionRow | None:
    """One indexed lookup joining the session and its user."""
    cur = await conn.execute(
        """
        select s.id as session_id, s.expires_at, s.last_seen_at, s.revoked_at,
               u.id as user_id, u.email, u.display_name, u.locale, u.ui_font, u.is_active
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


async def revoke_session(
    conn: Connection, session_id: UUID, reason: RevokedReason = "logout"
) -> bool:
    """End one session; False when it was already ended."""
    cur = await conn.execute(
        "update user_sessions set revoked_at = %s, revoked_reason = %s"
        " where id = %s and revoked_at is null",
        (clock.now(), reason, session_id),
    )
    return cur.rowcount > 0


async def revoke_user_sessions(
    conn: Connection,
    user_id: UUID,
    reason: RevokedReason = "operator",
    *,
    keep: UUID | None = None,
) -> int:
    """Revoke every active session of a user (except `keep`, the caller's own); their
    next request returns 401. Returns how many were revoked.

    Called on password changes, user deactivation, a member's last organization ending
    (#26), "Logga ut från alla andra enheter" and `crm user-revoke-sessions` (#107).
    """
    cur = await conn.execute(
        "update user_sessions set revoked_at = %s, revoked_reason = %s"
        " where user_id = %s and revoked_at is null and id is distinct from %s",
        (clock.now(), reason, user_id, keep),
    )
    return cur.rowcount


@dataclass(frozen=True)
class ActiveSession:
    id: UUID
    auth_method: str
    user_agent: str | None
    ip_prefix: str | None
    created_at: datetime
    last_seen_at: datetime


async def list_active_sessions(conn: Connection, user_id: UUID) -> list[ActiveSession]:
    """The user's sessions that still work (not revoked, expired or idle), newest activity
    first."""
    now = clock.now()
    cur = await conn.execute(
        """
        select id, auth_method, user_agent, ip_prefix, created_at, last_seen_at
        from user_sessions
        where user_id = %s and revoked_at is null and expires_at > %s and last_seen_at >= %s
        order by last_seen_at desc, created_at desc
        """,
        (user_id, now, now - IDLE_TIMEOUT),
    )
    return [ActiveSession(**row) for row in await cur.fetchall()]
