"""The users service: the only code that creates or changes `users` rows.

The CLI and the API both go through here, so every change emits its auth event with the
actor, and is recorded in the history/audit log once #18 lands. Users are never
hard-deleted by the app (the runtime role has no DELETE on `users`); GDPR erasure is a
separate audited flow (SEC epic).
"""

from dataclasses import dataclass
from uuid import UUID

import psycopg

from crm.auth import passwords, sessions
from crm.auth.events import emit_auth_event
from crm.auth.sessions import Connection
from crm.core import clock
from crm.core.text import normalize_email


class UserExistsError(Exception):
    """A user with this email already exists."""


class UserNotFoundError(Exception):
    """No user with this email."""


@dataclass(frozen=True)
class User:
    id: UUID
    email: str
    display_name: str
    password_hash: str | None
    locale: str | None  # the user's own choice (#134); None: the org default
    is_active: bool


async def get_by_email(conn: Connection, email: str) -> User | None:
    cur = await conn.execute(
        """
        select id, email, display_name, password_hash, locale, is_active
        from users where email = %s
        """,
        (normalize_email(email),),
    )
    row = await cur.fetchone()
    return User(**row) if row else None


async def _require(conn: Connection, email: str) -> User:
    user = await get_by_email(conn, email)
    if user is None:
        raise UserNotFoundError
    return user


async def create_user(
    conn: Connection,
    *,
    email: str,
    display_name: str,
    password: str | None,
    actor: str,
    email_unverified: bool = False,
) -> User:
    """Create a user. `password=None` creates a Microsoft-only user.

    `email_unverified=True` marks an account whose address nobody has proven (an
    invitation's "Skapa konto"): the verified Microsoft owner of the address takes it over
    on first sign-in (see `claim_unverified`).

    Raises PasswordPolicyError or UserExistsError.
    """
    normalized = normalize_email(email)
    if password is not None:
        passwords.check_policy(password, normalized)
    password_hash = passwords.hash_password(password) if password is not None else None
    try:
        async with conn.transaction():
            cur = await conn.execute(
                """
                insert into users (email, display_name, password_hash, email_unverified)
                values (%s, %s, %s, %s)
                returning id, email, display_name, password_hash, locale, is_active
                """,
                (normalized, display_name.strip(), password_hash, email_unverified),
            )
    except psycopg.errors.UniqueViolation:
        raise UserExistsError from None
    row = await cur.fetchone()
    if row is None:  # insert ... returning always returns the row
        raise RuntimeError("insert into users returned no row")
    user = User(**row)
    emit_auth_event("auth.user_created", user.id, actor=actor)
    return user


async def set_password(conn: Connection, *, email: str, password: str, actor: str) -> User:
    """Set a new password, void the user's open reset links and revoke every existing
    session of the user."""
    user = await _require(conn, email)
    passwords.check_policy(password, user.email)
    await conn.execute(
        "update users set password_hash = %s where id = %s",
        (passwords.hash_password(password), user.id),
    )
    await conn.execute(
        "update password_reset_tokens set used_at = %s where user_id = %s and used_at is null",
        (clock.now(), user.id),
    )
    emit_auth_event("auth.password_changed", user.id, actor=actor)
    await sessions.revoke_user_sessions(conn, user.id, "password_changed")
    emit_auth_event("auth.sessions_revoked", user.id, reason="password_changed", actor=actor)
    return user


async def rehash_password(conn: Connection, user_id: UUID, password: str) -> None:
    """Upgrade a hash made with older argon2 parameters (on successful login)."""
    await conn.execute(
        "update users set password_hash = %s where id = %s",
        (passwords.hash_password(password), user_id),
    )


async def deactivate_user(conn: Connection, *, email: str, actor: str) -> User:
    """Deactivate the user (never delete) and revoke all their sessions."""
    user = await _require(conn, email)
    await conn.execute("update users set is_active = false where id = %s", (user.id,))
    emit_auth_event("auth.user_deactivated", user.id, actor=actor)
    await sessions.revoke_user_sessions(conn, user.id, "deactivated")
    emit_auth_event("auth.sessions_revoked", user.id, reason="deactivated", actor=actor)
    return user


async def set_active(conn: Connection, user_id: UUID, *, active: bool, actor: str) -> bool:
    """Deactivate (revoking every session) or reactivate a user by id; False when there
    is no such user. Users are never deleted."""
    cur = await conn.execute(
        "update users set is_active = %s where id = %s returning id", (active, user_id)
    )
    if await cur.fetchone() is None:
        return False
    if active:
        emit_auth_event("auth.user_reactivated", user_id, actor=actor)
    else:
        emit_auth_event("auth.user_deactivated", user_id, actor=actor)
        await sessions.revoke_user_sessions(conn, user_id, "deactivated")
        emit_auth_event("auth.sessions_revoked", user_id, reason="deactivated", actor=actor)
    return True


async def record_login(conn: Connection, user_id: UUID) -> None:
    await conn.execute("update users set last_login_at = %s where id = %s", (clock.now(), user_id))


async def claim_unverified(conn: Connection, user_id: UUID) -> bool:
    """The verified owner of the address takes over an unverified account: the password
    (set by whoever held the invitation link) is cleared and every session revoked. Returns
    False, changing nothing, when the account was already verified.

    Security review 2026-12-06, finding 2 (account pre-hijacking).
    """
    cur = await conn.execute(
        """
        update users set email_unverified = false, password_hash = null
        where id = %s and email_unverified
        returning id
        """,
        (user_id,),
    )
    if await cur.fetchone() is None:
        return False
    emit_auth_event("auth.unverified_account_claimed", user_id, actor="microsoft")
    await sessions.revoke_user_sessions(conn, user_id, "password_changed")
    emit_auth_event("auth.sessions_revoked", user_id, reason="password_changed", actor="microsoft")
    return True
