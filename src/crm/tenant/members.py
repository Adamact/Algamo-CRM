"""Member management (#26): list, change role or title, deactivate, reactivate, leave.

Rules, enforced here in one transaction with `SELECT ... FOR UPDATE` on the
organization's active owner memberships (so two concurrent demotions cannot remove the
last owner):

- An organization always has at least one active owner (`last_owner`).
- Nobody changes their own role, except an owner stepping down while another active
  owner exists (`own_role`).
- Only owners (`members.manage_owners`) touch owners or grant Ägare.
- Deactivation applies on the member's next request (membership is loaded per request,
  #16) and only in this organization. Sessions are revoked only when the person has no
  active membership left anywhere.

Members are never deleted: deactivation keeps names, records and history.
"""

from typing import Any
from uuid import UUID

from psycopg import sql

from crm.audit.service import log_audit
from crm.auth import password_reset, sessions
from crm.auth.permissions import can, forbidden, is_known_role, is_owner_role, same_role
from crm.core import clock
from crm.core.errors import ApiError
from crm.entities.ownership import count_owned_records
from crm.tenant.context import OrgContext
from crm.tenant.hooks import run_membership_deactivated
from crm.tenant.tx import Connection

_COLUMNS = sql.SQL(
    "m.id, m.user_id, u.display_name as name, u.email, m.title, m.role, m.status,"
    " m.joined_at, m.last_seen_at, m.previous_role, m.deactivated_at"
)


def last_owner() -> ApiError:
    return ApiError(409, "last_owner")


async def list_members(conn: Connection, ctx: OrgContext, status: str = "active") -> list[dict]:
    status_filter = {"active": "active", "deactivated": "deactivated"}.get(status)
    cur = await conn.execute(
        sql.SQL(
            "select {} from memberships m join users u on u.id = m.user_id"
            " where m.organization_id = %(org)s"
            " and (%(status)s::text is null or m.status = %(status)s)"
            # users.display_name is collated sv-SE-x-icu: Å, Ä, Ö after Z.
            " order by u.display_name, u.email"
        ).format(_COLUMNS),
        {"org": ctx.org.id, "status": status_filter},
    )
    rows = await cur.fetchall()
    from crm.tenant.handover import latest_handovers_received

    received = await latest_handovers_received(conn, ctx, [row["user_id"] for row in rows])
    for row in rows:
        row["owned_records"] = await count_owned_records(conn, ctx, row["user_id"])
        row["is_self"] = row["user_id"] == ctx.user.id
        row["last_handover"] = received.get(row["user_id"])
    return rows


async def _target(conn: Connection, ctx: OrgContext, membership_id: UUID) -> dict[str, Any]:
    cur = await conn.execute(
        sql.SQL(
            "select {} from memberships m join users u on u.id = m.user_id"
            " where m.organization_id = %s and m.id = %s for update of m"
        ).format(_COLUMNS),
        (ctx.org.id, membership_id),
    )
    row = await cur.fetchone()
    if row is None:
        raise ApiError(404, "not_found")
    return row


async def _active_owner_ids(conn: Connection, ctx: OrgContext) -> list[UUID]:
    """Lock and return the organization's active owner memberships."""
    cur = await conn.execute(
        "select id from memberships where organization_id = %s and role = 'owner'"
        " and status = 'active' for update",
        (ctx.org.id,),
    )
    return [row["id"] for row in await cur.fetchall()]


async def _ensure_another_owner(conn: Connection, ctx: OrgContext, membership_id: UUID) -> None:
    owners = await _active_owner_ids(conn, ctx)
    if not [owner for owner in owners if owner != membership_id]:
        raise last_owner()


def _require_owner_rights(ctx: OrgContext, *roles: str | None) -> None:
    if any(is_owner_role(r) for r in roles) and not can(ctx, "members.manage_owners"):
        raise forbidden()


async def change_role(
    conn: Connection, ctx: OrgContext, membership_id: UUID, role: str
) -> dict[str, Any]:
    if not is_known_role(role):
        raise ApiError(422, "validation_error", details={"fields": {"role": "literal_error"}})
    # Lock the owners first, always in the same order, so concurrent changes serialize.
    await _active_owner_ids(conn, ctx)
    target = await _target(conn, ctx, membership_id)
    if target["status"] != "active":
        raise ApiError(409, "membership_inactive")
    if same_role(target["role"], role):
        return target
    _require_owner_rights(ctx, target["role"], role)
    if target["user_id"] == ctx.user.id and not (
        is_owner_role(target["role"]) and can(ctx, "members.manage_owners")
    ):
        raise ApiError(403, "own_role")
    if is_owner_role(target["role"]):
        await _ensure_another_owner(conn, ctx, membership_id)
    await conn.execute(
        "update memberships set role = %s, updated_by_user_id = %s"
        " where organization_id = %s and id = %s",
        (role, ctx.user.id, ctx.org.id, membership_id),
    )
    await log_audit(
        conn,
        ctx,
        "member.role_changed",
        target=("membership", membership_id),
        metadata={"from_role": target["role"], "to_role": role},
    )
    return {**target, "role": role}


async def change_title(
    conn: Connection, ctx: OrgContext, membership_id: UUID, title: str | None
) -> dict[str, Any]:
    target = await _target(conn, ctx, membership_id)
    _require_owner_rights(ctx, target["role"])
    title = (title or "").strip() or None
    await conn.execute(
        "update memberships set title = %s, updated_by_user_id = %s"
        " where organization_id = %s and id = %s",
        (title, ctx.user.id, ctx.org.id, membership_id),
    )
    return {**target, "title": title}


async def _deactivate(
    conn: Connection, ctx: OrgContext, target: dict[str, Any], action: str
) -> None:
    if is_owner_role(target["role"]):
        await _ensure_another_owner(conn, ctx, target["id"])
    await conn.execute(
        """
        update memberships
        set status = 'deactivated', deactivated_at = %s, deactivated_by_user_id = %s,
            previous_role = role, updated_by_user_id = %s
        where organization_id = %s and id = %s and status = 'active'
        """,
        (clock.now(), ctx.user.id, ctx.user.id, ctx.org.id, target["id"]),
    )
    await run_membership_deactivated(conn, ctx, {**target, "status": "deactivated"})
    cur = await conn.execute("select crm_active_membership_count(%s) as n", (target["user_id"],))
    row = await cur.fetchone()
    if row is not None and row["n"] == 0:
        # No organization left: end every session now (#8).
        await sessions.revoke_user_sessions(conn, target["user_id"], "deactivated")
    await log_audit(conn, ctx, action, target=("membership", target["id"]))


async def deactivate(conn: Connection, ctx: OrgContext, membership_id: UUID) -> None:
    await _active_owner_ids(conn, ctx)
    target = await _target(conn, ctx, membership_id)
    if target["status"] != "active":
        return  # already deactivated: a no-op
    if target["user_id"] == ctx.user.id:
        raise ApiError(403, "use_leave")
    _require_owner_rights(ctx, target["role"])
    await _deactivate(conn, ctx, target, "member.deactivated")


async def leave(conn: Connection, ctx: OrgContext) -> None:
    await _active_owner_ids(conn, ctx)
    target = await _target(conn, ctx, ctx.membership.id)
    await _deactivate(conn, ctx, target, "member.left")


async def reactivate(
    conn: Connection, ctx: OrgContext, membership_id: UUID, role: str | None = None
) -> dict[str, Any]:
    target = await _target(conn, ctx, membership_id)
    if target["status"] == "active":
        return target
    new_role = role or target["previous_role"] or "member"
    if not is_known_role(new_role):
        raise ApiError(422, "validation_error", details={"fields": {"role": "literal_error"}})
    _require_owner_rights(ctx, new_role, target["previous_role"])
    await conn.execute(
        """
        update memberships
        set status = 'active', role = %s, deactivated_at = null,
            deactivated_by_user_id = null, previous_role = null, updated_by_user_id = %s
        where organization_id = %s and id = %s
        """,
        (new_role, ctx.user.id, ctx.org.id, membership_id),
    )
    await log_audit(
        conn,
        ctx,
        "member.reactivated",
        target=("membership", membership_id),
        metadata={"role": new_role},
    )
    return {**target, "status": "active", "role": new_role}


async def reset_link_problem(
    conn: Connection, ctx: OrgContext, member: dict[str, Any], platform_admin_ids: frozenset[UUID]
) -> str | None:
    """Why an admin of this organization may not make a password reset link for the
    member, or None. Only for an active account whose memberships are all in this
    organization: otherwise the link would let this organization's admin into another
    organization (or into the platform admin's account). Owners only for owners."""
    if member["user_id"] == ctx.user.id:
        return "reset_self"
    if not can(ctx, "members.manage") or (
        is_owner_role(member["role"]) and not can(ctx, "members.manage_owners")
    ):
        return "forbidden"
    if member["status"] != "active":
        return "member_inactive"
    if member["user_id"] in platform_admin_ids:
        return "reset_other_organizations"
    cur = await conn.execute(
        "select u.is_active, crm_user_other_org_count(u.id) as other_orgs"
        " from users u where u.id = %s",
        (member["user_id"],),
    )
    row = await cur.fetchone()
    if row is None or not row["is_active"]:
        return "member_inactive"
    if row["other_orgs"]:
        return "reset_other_organizations"
    return None


async def create_reset_link(
    conn: Connection, ctx: OrgContext, membership_id: UUID, platform_admin_ids: frozenset[UUID]
) -> str:
    """A single-use password reset token (60 minutes) for a member of this organization
    only; returns the raw token, shown once. Nothing is sent (R1)."""
    member = await _target(conn, ctx, membership_id)
    problem = await reset_link_problem(conn, ctx, member, platform_admin_ids)
    if problem == "forbidden":
        raise forbidden()
    if problem is not None:
        raise ApiError(409, problem)
    token = await password_reset.create_reset_link(
        conn, member["user_id"], actor_user_id=ctx.user.id
    )
    await log_audit(
        conn, ctx, "member.password_reset_link_created", target=("membership", membership_id)
    )
    return token
