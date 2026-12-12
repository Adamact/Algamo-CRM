"""Password reset links made by an admin (#25): the CLI, the platform admin's user page or
an org admin for a member who belongs to their organization only. The CRM never emails them (R1).

`crm user-reset-link --email` creates a single-use token valid for 60 minutes and prints
`{APP_BASE_URL}/reset-password/{token}`; the admin shares it manually. Only the SHA-256
of the token is stored. Setting a new password consumes the token and signs the user out
everywhere. Both steps are audited at platform level with ids only.
"""

import hashlib
import secrets
from datetime import timedelta
from uuid import UUID

from psycopg.types.json import Jsonb

from crm.auth import passwords, sessions
from crm.auth.events import emit_auth_event
from crm.auth.sessions import Connection
from crm.core import clock
from crm.core.errors import ApiError
from crm.core.logging import request_id_var

LIFETIME = timedelta(minutes=60)


def hash_token(token: str) -> bytes:
    return hashlib.sha256(token.encode("utf-8")).digest()


def reset_url(base_url: str, token: str) -> str:
    return f"{base_url.rstrip('/')}/reset-password/{token}"


async def _platform_audit(conn: Connection, action: str, user_id: UUID, actor: UUID | None) -> None:
    await conn.execute(
        "select crm_insert_platform_audit(%s, %s, %s, null, null, null, 'success', %s, %s, null,"
        " null)",
        (
            actor,
            "system" if actor is None else "user",
            action,
            request_id_var.get(),
            Jsonb({"user_id": str(user_id)}),
        ),
    )


async def create_reset_link(
    conn: Connection, user_id: UUID, *, actor_user_id: UUID | None = None
) -> str:
    """Create a token for the user; returns the raw token (shown to the admin once).
    `actor_user_id` is the platform admin or org admin who asked for it (None: the CLI)."""
    token = secrets.token_urlsafe(32)
    now = clock.now()
    await conn.execute(
        "insert into password_reset_tokens (user_id, token_hash, created_at, expires_at)"
        " values (%s, %s, %s, %s)",
        (user_id, hash_token(token), now, now + LIFETIME),
    )
    await _platform_audit(conn, "auth.password_reset_link_created", user_id, actor_user_id)
    emit_auth_event(
        "auth.password_reset_link_created",
        user_id,
        actor=f"user:{actor_user_id}" if actor_user_id else "system:cli",
    )
    return token


def invalid() -> ApiError:
    return ApiError(404, "reset_link_invalid")


async def reset_password(conn: Connection, token: str, new_password: str) -> UUID:
    """Set a new password with a valid token. Raises `reset_link_invalid` or a
    PasswordPolicyError; consumes the token and revokes every session of the user."""
    cur = await conn.execute(
        """
        select t.id, t.user_id, t.expires_at, t.used_at, u.email, u.is_active
        from password_reset_tokens t join users u on u.id = t.user_id
        where t.token_hash = %s
        for update of t
        """,
        (hash_token(token),),
    )
    row = await cur.fetchone()
    now = clock.now()
    if (
        row is None
        or row["used_at"] is not None
        or row["expires_at"] <= now
        or not row["is_active"]
    ):
        raise invalid()
    passwords.check_policy(new_password, row["email"])
    await conn.execute(
        "update users set password_hash = %s where id = %s",
        (passwords.hash_password(new_password), row["user_id"]),
    )
    # Consume this link and every other open link of the user: a second link made earlier
    # (or leaked) must not set the password again after the owner has just reset it.
    await conn.execute(
        "update password_reset_tokens set used_at = %s where user_id = %s and used_at is null",
        (now, row["user_id"]),
    )
    await sessions.revoke_user_sessions(conn, row["user_id"], "password_changed")
    await _platform_audit(conn, "auth.password_reset_completed", row["user_id"], row["user_id"])
    emit_auth_event("auth.password_changed", row["user_id"], reason="reset_link")
    return row["user_id"]
