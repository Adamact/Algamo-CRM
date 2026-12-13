"""Joining an organization through an invitation link (#25).

The token is the credential: it is hashed and looked up through
`crm_lookup_invitation` (no organization context exists yet). Acceptance runs in one
`bootstrap_tx`: the invitation is locked (`FOR UPDATE`) and re-checked, then the user's
membership is created, or an earlier deactivated membership is **reactivated on the same
row** so its history stays together, and the invitation is marked accepted.
"""

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
from uuid import UUID

from psycopg.types.json import Jsonb

from crm.core import clock
from crm.core.db import Database
from crm.core.errors import ApiError
from crm.core.logging import request_id_var
from crm.core.text import normalize_email
from crm.tenant.invitations import hash_token
from crm.tenant.tx import Connection, bootstrap_tx

if TYPE_CHECKING:
    from crm.auth.microsoft import MicrosoftIdentity


@dataclass(frozen=True)
class Invitation:
    id: UUID
    organization_id: UUID
    organization_name: str
    organization_slug: str
    role: str
    email: str
    require_email_match: bool
    state: str  # valid | expired | revoked | accepted


def invalid() -> ApiError:
    """The same answer for unknown, expired, revoked and used links."""
    return ApiError(404, "invitation_invalid")


async def lookup(conn: Connection, token: str) -> Invitation | None:
    try:
        digest = hash_token(token)
    except UnicodeEncodeError:
        return None
    cur = await conn.execute("select * from crm_lookup_invitation(%s)", (digest,))
    row = await cur.fetchone()
    return _from_row(row) if row else None


def _from_row(row: dict[str, Any]) -> Invitation:
    return Invitation(
        id=row["invitation_id"],
        organization_id=row["organization_id"],
        organization_name=row["organization_name"],
        organization_slug=row["organization_slug"],
        role=row["role"],
        email=row["email"],
        require_email_match=row["require_email_match"],
        state=row["state"],
    )


async def by_id(conn: Connection, invitation_id: UUID) -> Invitation | None:
    """For the Microsoft callback, which carries the invitation id, not the token."""
    cur = await conn.execute("select * from crm_invitation_by_id(%s)", (invitation_id,))
    row = await cur.fetchone()
    return _from_row(row) if row else None


async def pending_for_email(conn: Connection, email: str) -> list[Invitation]:
    """Valid invitations to exactly this (normalized) address, newest first: how Google
    sign-in (#124) finds the invitations of a verified address that has no account yet."""
    cur = await conn.execute(
        "select * from crm_pending_invitations_for_email(%s)", (normalize_email(email),)
    )
    return [_from_row(row) for row in await cur.fetchall()]


async def valid_invitation(db: Database, token: str) -> Invitation:
    async with db.transaction() as conn:
        invitation = await lookup(conn, token)
    if invitation is None or invitation.state != "valid":
        raise invalid()
    return invitation


def email_mismatch(invitation: Invitation, user_email: str) -> bool:
    return invitation.require_email_match and normalize_email(user_email) != invitation.email


@dataclass(frozen=True)
class Accepted:
    organization_slug: str
    already_member: bool


async def _audit_joined(conn: Connection, invitation: Invitation, user_id: UUID) -> None:
    # Before the member has an OrgContext: write the row directly, in this transaction.
    await conn.execute(
        """
        insert into audit_log
            (organization_id, actor_user_id, actor_type, action, target_type, target_id,
             request_id, metadata)
        values (%s, %s, 'user', 'member.joined', 'invitation', %s, %s, %s)
        """,
        (
            invitation.organization_id,
            user_id,
            invitation.id,
            request_id_var.get(),
            Jsonb({"role": invitation.role}),
        ),
    )


async def accept(
    db: Database, invitation_id: UUID, organization_id: UUID, user_id: UUID, user_email: str
) -> Accepted:
    """Turn a valid invitation into an active membership. Raises `invitation_invalid` or
    `invitation_email_mismatch`."""
    async with bootstrap_tx(db, organization_id, user_id, source="ui") as conn:
        cur = await conn.execute(
            """
            select i.id, i.email, i.role, i.require_email_match, i.expires_at, i.accepted_at,
                   i.revoked_at, i.deleted_at, o.slug, o.name, o.archived_at
            from invitations i join organizations o on o.id = i.organization_id
            where i.organization_id = %s and i.id = %s
            for update of i
            """,
            (organization_id, invitation_id),
        )
        row = await cur.fetchone()
        now = clock.now()
        if (
            row is None
            or row["accepted_at"] is not None
            or row["revoked_at"] is not None
            or row["deleted_at"] is not None
            or row["archived_at"] is not None
            or row["expires_at"] <= now
        ):
            raise invalid()
        invitation = Invitation(
            id=row["id"],
            organization_id=organization_id,
            organization_name=row["name"],
            organization_slug=row["slug"],
            role=row["role"],
            email=row["email"],
            require_email_match=row["require_email_match"],
            state="valid",
        )
        if email_mismatch(invitation, user_email):
            raise ApiError(
                403,
                "invitation_email_mismatch",
                details={"invitation_email": invitation.email, "user_email": user_email},
            )

        cur = await conn.execute(
            "select id, status from memberships where organization_id = %s and user_id = %s"
            " for update",
            (organization_id, user_id),
        )
        membership: dict[str, Any] | None = await cur.fetchone()
        already = membership is not None and membership["status"] == "active"
        if membership is None:
            await conn.execute(
                """
                insert into memberships
                    (organization_id, user_id, role, invited_by_user_id, created_by_user_id,
                     updated_by_user_id)
                select %s, %s, %s, created_by_user_id, %s, %s
                from invitations where id = %s
                """,
                (organization_id, user_id, invitation.role, user_id, user_id, invitation.id),
            )
        elif not already:
            # Back after an earlier period: the same row, so its history stays together.
            await conn.execute(
                """
                update memberships
                set status = 'active', role = %s, deactivated_at = null,
                    deactivated_by_user_id = null, previous_role = null,
                    joined_at = %s, updated_by_user_id = %s
                where id = %s
                """,
                (invitation.role, now, user_id, membership["id"]),
            )
        await conn.execute(
            "update invitations set accepted_at = %s, accepted_by_user_id = %s,"
            " updated_by_user_id = %s where id = %s",
            (now, user_id, user_id, invitation.id),
        )
        if not already:
            await _audit_joined(conn, invitation, user_id)
    return Accepted(organization_slug=invitation.organization_slug, already_member=already)


class JoinDenied(Exception):
    """`code` for /invite-return: invitation_invalid, invitation_email_mismatch,
    unverified_email or inactive."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


async def join_with_microsoft(
    db: Database, invitation_id: UUID, identity: "MicrosoftIdentity"
) -> tuple[UUID, Accepted]:
    """ "Gå med med Microsoft": sign in the linked user, or link/create one for the
    identity's verified email, then accept. Raises JoinDenied.

    An unknown identity is only ever linked to the account of its **own verified email**,
    never to the invitation's address: with `require_email_match` off, the invitation says
    nothing about who owns the address, so resolving the invitation's email would let any
    org admin take over that account (security review 2026-12-06, finding 1).
    """
    from crm.auth import identities, users

    async with db.transaction() as conn:
        invitation = await by_id(conn, invitation_id)
        if invitation is None or invitation.state != "valid":
            raise JoinDenied("invitation_invalid")
        user = await identities.user_by_identity(conn, identity)
        if user is None:
            email = identities.verified_email(identity)
            if email is None:
                raise JoinDenied("unverified_email")
            if email_mismatch(invitation, email):
                raise JoinDenied("invitation_email_mismatch")
            user = await users.get_by_email(conn, email)
            if user is None:
                user = await users.create_user(
                    conn,
                    email=email,
                    display_name=email.split("@")[0].replace(".", " ").title(),
                    password=None,
                    actor="invitation",
                )
                await identities.link_identity(conn, user.id, identity, email)
            else:
                if not user.is_active:
                    raise JoinDenied("inactive")
                try:
                    user = await identities.link_verified(conn, user, identity)
                except identities.SignInDenied as denied:
                    raise JoinDenied(denied.reason) from None
        if not user.is_active:
            raise JoinDenied("inactive")
        if email_mismatch(invitation, user.email):
            raise JoinDenied("invitation_email_mismatch")
    try:
        accepted = await accept(db, invitation.id, invitation.organization_id, user.id, user.email)
    except ApiError as error:
        raise JoinDenied(error.code) from None
    return user.id, accepted
