"""The platform admin's user management: every account with its memberships, inviting an
address into any organization, password reset links and (de)activating accounts.

Being platform admin still grants no access to any organization's records (#17): the
list shows names, addresses, roles and statuses only, through the SECURITY DEFINER
function `crm_admin_list_memberships` (0040). Inviting runs in `bootstrap_tx` scoped to
the target organization, with the platform admin as the actor of the `member.invited`
row in that organization's audit log. The CRM sends nothing (R1): links are returned
once for the admin to share.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from crm.audit.service import log_platform_audit
from crm.auth import password_reset, users
from crm.auth.permissions import is_known_role
from crm.core.db import Database
from crm.core.errors import ApiError
from crm.tenant.invitations import (
    get_invitation_by_id,
    insert_invitation,
    prepare_invitation,
    revoke_as,
)
from crm.tenant.tx import bootstrap_tx, unsafe_cross_org


@dataclass(frozen=True)
class AdminInvitation:
    invitation: dict[str, Any]
    token: str
    organization_name: str
    organization_slug: str
    organization_time_zone: str


async def list_users(db: Database) -> list[dict[str, Any]]:
    """Every user (newest first) with their memberships; never record data."""
    async with unsafe_cross_org(db, reason="platform admin user list") as conn:
        cur = await conn.execute(
            """
            select u.id, u.email, u.display_name, u.is_active, u.last_login_at, u.created_at,
                   u.password_hash is not null as has_password,
                   exists (select 1 from user_identities i
                           where i.user_id = u.id and i.provider = 'microsoft')
                       as has_microsoft,
                   exists (select 1 from user_identities i
                           where i.user_id = u.id and i.provider = 'google')
                       as has_google
            from users u
            order by u.created_at desc, u.id
            """
        )
        rows = await cur.fetchall()
        cur = await conn.execute(
            "select user_id, organization_id, organization_name, organization_slug, role,"
            " status from crm_admin_list_memberships()"
        )
        memberships = await cur.fetchall()
    by_user: dict[UUID, list[dict[str, Any]]] = {}
    for membership in memberships:
        by_user.setdefault(membership["user_id"], []).append(membership)
    return [{**row, "memberships": by_user.get(row["id"], [])} for row in rows]


async def _organization(conn: Any, organization_id: UUID) -> dict[str, Any]:
    # bootstrap_tx scopes the transaction to this id: RLS shows the organization itself.
    cur = await conn.execute(
        "select id, name, slug, time_zone, archived_at from organizations where id = %s",
        (organization_id,),
    )
    row = await cur.fetchone()
    if row is None or row["archived_at"] is not None:
        raise ApiError(404, "not_found")
    return row


async def invite(
    db: Database,
    *,
    admin_id: UUID,
    organization_id: UUID,
    email: str,
    role: str,
    message: str | None = None,
    require_email_match: bool = True,
    replace: bool = False,
    request_id: str | None = None,
) -> AdminInvitation:
    """An invitation into any organization, any role (owner too). New addresses create
    their account when they accept; existing accounts join with their own sign-in."""
    if not is_known_role(role):
        raise ApiError(422, "validation_error", details={"fields": {"role": "literal_error"}})
    async with bootstrap_tx(db, organization_id, admin_id, "ui") as conn:
        organization = await _organization(conn, organization_id)

        async def revoke(invitation_id: UUID) -> None:
            await revoke_as(
                conn,
                organization_id=organization_id,
                actor_user_id=admin_id,
                actor_type="user",
                request_id=request_id,
                invitation_id=invitation_id,
            )

        address, message = await prepare_invitation(
            conn,
            organization_id=organization_id,
            email=email,
            message=message,
            replace=replace,
            revoke=revoke,
        )
        invitation_id, token = await insert_invitation(
            conn,
            organization_id=organization_id,
            email=address,
            role=role,
            message=message,
            require_email_match=require_email_match,
            actor_user_id=admin_id,
            actor_type="user",
            request_id=request_id,
        )
        invitation = await get_invitation_by_id(conn, organization_id, invitation_id)
    return AdminInvitation(
        invitation=invitation,
        token=token,
        organization_name=organization["name"],
        organization_slug=organization["slug"],
        organization_time_zone=organization["time_zone"],
    )


async def _active_user(conn: Any, user_id: UUID) -> dict[str, Any]:
    cur = await conn.execute("select id, is_active from users where id = %s", (user_id,))
    row = await cur.fetchone()
    if row is None:
        raise ApiError(404, "not_found")
    return row


async def reset_link(db: Database, *, admin_id: UUID, user_id: UUID) -> str:
    """A single-use password reset token (60 minutes) for an active account."""
    async with db.transaction() as conn:
        user = await _active_user(conn, user_id)
        if not user["is_active"]:
            raise ApiError(409, "user_inactive")
        return await password_reset.create_reset_link(conn, user_id, actor_user_id=admin_id)


async def set_active(db: Database, *, admin_id: UUID, user_id: UUID, active: bool) -> None:
    """Deactivate (signs the account out everywhere) or reactivate an account. The
    platform admin cannot deactivate their own account (no lock-out)."""
    if not active and user_id == admin_id:
        raise ApiError(409, "cannot_deactivate_self")
    async with db.transaction() as conn:
        await _active_user(conn, user_id)
        await users.set_active(conn, user_id, active=active, actor=f"user:{admin_id}")
        await log_platform_audit(
            conn,
            "admin.user_reactivated" if active else "admin.user_deactivated",
            actor_user_id=admin_id,
            metadata={"user_id": str(user_id)},
        )


def iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None
