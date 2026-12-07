"""Linking Microsoft accounts to CRM users (#7).

Microsoft sign-in never creates access on its own:

- A known identity (`tid` + `oid`) signs in its user, if the user is active.
- An unknown identity is linked only through a **verified** email (`xms_edov`, or a
  personal Microsoft account) that matches an existing active user. Never
  `preferred_username`, never the email claim alone without verification.
- Otherwise sign-in is denied (`no_account`, `unverified_email`, `inactive`). No self-signup.

A user can have several identities (work and personal account) as long as each verified
email matches that same user.
"""

from dataclasses import dataclass

from crm.auth.events import emit_auth_event
from crm.auth.microsoft import MicrosoftIdentity
from crm.auth.sessions import Connection
from crm.auth.users import User, claim_unverified, get_by_email
from crm.core import clock
from crm.core.text import normalize_email

PROVIDER = "microsoft"


class SignInDenied(Exception):
    """`reason` is a login page code: no_account, unverified_email or inactive."""

    def __init__(self, reason: str, user_id: object | None = None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.user_id = user_id


@dataclass(frozen=True)
class ResolvedUser:
    user: User
    linked: bool


async def user_by_identity(conn: Connection, identity: MicrosoftIdentity) -> User | None:
    cur = await conn.execute(
        """
        select u.id, u.email, u.display_name, u.password_hash, u.locale, u.is_active
        from user_identities i join users u on u.id = i.user_id
        where i.provider = %s and i.tenant_id = %s and i.object_id = %s
        """,
        (PROVIDER, identity.tenant_id, identity.object_id),
    )
    row = await cur.fetchone()
    return User(**row) if row else None


async def resolve_user(conn: Connection, identity: MicrosoftIdentity) -> ResolvedUser:
    """The CRM user for this Microsoft identity, linking it if needed. Raises SignInDenied."""
    user = await user_by_identity(conn, identity)
    if user is not None:
        if not user.is_active:
            raise SignInDenied("inactive", user.id)
        await conn.execute(
            """
            update user_identities set last_login_at = %s
            where provider = %s and tenant_id = %s and object_id = %s
            """,
            (clock.now(), PROVIDER, identity.tenant_id, identity.object_id),
        )
        return ResolvedUser(user=user, linked=False)

    if identity.email is None or not identity.email_verified:
        raise SignInDenied("unverified_email")
    email = normalize_email(identity.email)
    user = await get_by_email(conn, email)
    if user is None:
        raise SignInDenied("no_account")
    if not user.is_active:
        raise SignInDenied("inactive", user.id)
    user = await link_verified(conn, user, identity)
    return ResolvedUser(user=user, linked=True)


def verified_email(identity: MicrosoftIdentity) -> str | None:
    """The identity's email, normalized, only when Microsoft vouches for it."""
    if identity.email is None or not identity.email_verified:
        return None
    return normalize_email(identity.email)


async def link_verified(conn: Connection, user: User, identity: MicrosoftIdentity) -> User:
    """Link `identity` to the existing `user`, which must own the identity's verified email.

    The only way an identity joins an existing account (security review 2026-12-06,
    findings 1 and 2):
    - never without a verified email equal to the account's email, whatever invitation or
      flag led here;
    - an account nobody had proven the address of (an invitation's "Skapa konto") is taken
      over by the verified owner: its password is cleared and its sessions revoked.
    """
    if verified_email(identity) != user.email:
        raise SignInDenied("unverified_email", user.id)
    if await claim_unverified(conn, user.id):
        user = User(
            id=user.id,
            email=user.email,
            display_name=user.display_name,
            password_hash=None,
            locale=user.locale,
            is_active=user.is_active,
        )
    await link_identity(conn, user.id, identity, user.email)
    return user


async def link_identity(
    conn: Connection, user_id: object, identity: MicrosoftIdentity, email: str
) -> None:
    """Insert the identity row. Callers check ownership first: `link_verified` for an
    existing user, or a user just created from the identity's verified email."""
    # `on conflict do nothing`: two concurrent first sign-ins link once.
    await conn.execute(
        """
        insert into user_identities
            (user_id, provider, tenant_id, object_id, email_at_link, last_login_at)
        values (%s, %s, %s, %s, %s, %s)
        on conflict (provider, tenant_id, object_id) do nothing
        """,
        (user_id, PROVIDER, identity.tenant_id, identity.object_id, email, clock.now()),
    )
    emit_auth_event("auth.identity_linked", user_id, method=PROVIDER)
