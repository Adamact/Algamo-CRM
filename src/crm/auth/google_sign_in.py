"""Who a Google account signs in as (#124). Never auto-provisioning into an organization:

1. A linked Google identity (issuer + `sub`) signs in its user, if active.
2. Otherwise Google must vouch for the address (`email_verified`) **and be authoritative
   for it** (a Workspace account, or @gmail.com; crm.auth.google.email_authoritative),
   and it is linked only
   - to the existing active user with exactly that address (crm.auth.identities), or
   - to a **pending invitation** to exactly that address (#25): the user is created from
     the verified address, the identity linked, and every such invitation accepted. If
     none can be accepted any more (revoked, expired or used meanwhile), the sign-in is
     refused as `no_invitation` and no session is made.
3. Anything else is refused: `no_invitation` ("Du har ingen inbjudan till Älgamo CRM"),
   `unverified_email`, `unverified_domain` (a consumer Google account on an outside
   address) or `inactive`.

A user in several organizations keeps this one Google login; which organization a draft or
a record belongs to is always the active organization of the request (crm.tenant).
"""

from dataclasses import dataclass
from uuid import UUID

from crm.auth import identities, users
from crm.auth.google import GoogleIdentity
from crm.core.db import Database
from crm.core.errors import ApiError
from crm.tenant import invitation_accept


class GoogleSignInDenied(Exception):
    """`code` for the login page: no_invitation, unverified_email, unverified_domain or
    inactive."""

    def __init__(self, code: str, user_id: object | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.user_id = user_id


@dataclass(frozen=True)
class GoogleSignIn:
    user_id: UUID
    # Whether this sign-in linked the Google account (first sign-in with it).
    linked: bool
    # Organizations joined through pending invitations, newest first.
    joined_slugs: tuple[str, ...] = ()


def _display_name(identity: GoogleIdentity, email: str) -> str:
    return identity.name or email.split("@")[0].replace(".", " ").title()


async def resolve(db: Database, identity: GoogleIdentity) -> GoogleSignIn:
    """The user this Google identity signs in as; raises GoogleSignInDenied."""
    async with db.transaction() as conn:
        try:
            resolved = await identities.resolve_user(conn, identity)
        except identities.SignInDenied as denied:
            if denied.reason == "unverified_email" and identity.outside_domain:
                raise GoogleSignInDenied("unverified_domain", denied.user_id) from None
            if denied.reason != "no_account":
                raise GoogleSignInDenied(denied.reason, denied.user_id) from None
        else:
            await users.record_login(conn, resolved.user.id)
            return GoogleSignIn(user_id=resolved.user.id, linked=resolved.linked)

        # No account with the verified address: only a pending invitation lets it in.
        email = identities.verified_email(identity)
        if email is None:  # resolve_user refused unverified addresses already
            raise GoogleSignInDenied("unverified_email")
        invitations = await invitation_accept.pending_for_email(conn, email)
        if not invitations:
            raise GoogleSignInDenied("no_invitation")
        try:
            user = await users.create_user(
                conn,
                email=email,
                display_name=_display_name(identity, email),
                password=None,
                actor="invitation",
            )
        except users.UserExistsError:
            # Created concurrently (another tab): the next sign-in links it.
            raise GoogleSignInDenied("no_invitation") from None
        await identities.link_identity(conn, user.id, identity, email)
        await users.record_login(conn, user.id)

    joined: list[str] = []
    for invitation in invitations:
        try:
            accepted = await invitation_accept.accept(
                db, invitation.id, invitation.organization_id, user.id, user.email
            )
        except ApiError:
            # Revoked or used meanwhile: the others still count.
            continue
        joined.append(accepted.organization_slug)
    if not joined:
        # Every invitation went away between the lookup and the accept: no session for an
        # account no invitation stands behind. crm_app cannot delete users, so the new
        # account stays without an organization (like "Gå med med Microsoft" when its
        # accept fails); a later invitation lets it in.
        raise GoogleSignInDenied("no_invitation", user.id)
    return GoogleSignIn(user_id=user.id, linked=True, joined_slugs=tuple(joined))
