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

End dates (#32): `access_until` ("Åtkomst till och med") is the last day a member has
access. `deactivate_expired` (the hourly job `membership_expiry`) deactivates memberships
whose date has passed in the organization's time zone, as the system, with the same hooks
and audit row as a manual deactivation, and never the last active owner.
"""

from datetime import date, timedelta
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from psycopg import sql

from crm.audit.service import log_audit, log_audit_as
from crm.auth import password_reset, sessions
from crm.auth.permissions import can, forbidden, is_known_role, is_owner_role, same_role
from crm.core import clock
from crm.core.errors import ApiError
from crm.entities.ownership import count_owned_records
from crm.mail.repo import links as mail_links
from crm.tenant.context import OrgContext
from crm.tenant.hooks import MembershipDeactivated, run_membership_deactivated
from crm.tenant.tx import Connection

_COLUMNS = sql.SQL(
    "m.id, m.user_id, u.display_name as name, u.email, m.title, m.role, m.status,"
    " m.joined_at, m.last_seen_at, m.previous_role, m.deactivated_at, m.access_until"
)

# The admin banner counts memberships ending within this many days.
EXPIRY_WARNING_DAYS = 14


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
    await _apply_deactivation(
        conn,
        MembershipDeactivated(
            organization_id=ctx.org.id,
            membership={**target, "status": "deactivated"},
            actor_user_id=ctx.user.id,
            reason="left" if action == "member.left" else "removed",
            request_id=ctx.request_id,
        ),
        action,
    )


async def _apply_deactivation(conn: Connection, event: MembershipDeactivated, action: str) -> None:
    """Deactivate, run the hooks, end the sessions of someone with no organization left
    and write the audit row, for a member's request or for the system."""
    target = event.membership
    actor = event.actor_user_id
    await conn.execute(
        """
        update memberships
        set status = 'deactivated', deactivated_at = %s, deactivated_by_user_id = %s,
            previous_role = role, updated_by_user_id = %s
        where organization_id = %s and id = %s and status = 'active'
        """,
        (clock.now(), actor, actor, event.organization_id, target["id"]),
    )
    await run_membership_deactivated(conn, event)
    cur = await conn.execute("select crm_active_membership_count(%s) as n", (target["user_id"],))
    row = await cur.fetchone()
    if row is not None and row["n"] == 0:
        # No organization left: end every session now (#8).
        await sessions.revoke_user_sessions(conn, target["user_id"], "deactivated")
    await log_audit_as(
        conn,
        organization_id=event.organization_id,
        actor_user_id=actor,
        actor_type=event.actor_type,
        request_id=event.request_id,
        action=action,
        target=("membership", target["id"]),
        metadata={"reason": event.reason}
        if event.reason in ("access_until", "org_offboarding")
        else None,
    )


def org_today(ctx: OrgContext) -> date:
    return clock.today(ZoneInfo(ctx.org.time_zone))


async def set_access_until(
    conn: Connection, ctx: OrgContext, membership_id: UUID, access_until: date | None
) -> dict[str, Any]:
    """Set or clear "Åtkomst till och med". Today is the earliest date: the member then
    keeps access for the rest of the day. The change is in the membership's history."""
    target = await _target(conn, ctx, membership_id)
    _require_owner_rights(ctx, target["role"])
    if target["status"] != "active":
        raise ApiError(409, "membership_inactive")
    if access_until is not None and access_until < org_today(ctx):
        raise ApiError(422, "validation_error", details={"fields": {"access_until": "date_past"}})
    if target["access_until"] != access_until:
        await conn.execute(
            "update memberships set access_until = %s, updated_by_user_id = %s"
            " where organization_id = %s and id = %s",
            (access_until, ctx.user.id, ctx.org.id, membership_id),
        )
    return {**target, "access_until": access_until}


async def expiry_summary(conn: Connection, ctx: OrgContext) -> dict[str, int]:
    """For the admin banner: active memberships that end within EXPIRY_WARNING_DAYS, and
    owners whose date has passed but who stay because they are the last owner."""
    today = org_today(ctx)
    cur = await conn.execute(
        "select count(*) filter (where access_until between %(today)s and %(until)s) as expiring,"
        " count(*) filter (where access_until < %(today)s and role = 'owner') as overdue_owners"
        " from memberships where organization_id = %(org)s and status = 'active'"
        " and access_until is not null",
        {"org": ctx.org.id, "today": today, "until": today + timedelta(days=EXPIRY_WARNING_DAYS)},
    )
    row = await cur.fetchone()
    return {
        "expiring": row["expiring"] if row else 0,
        "overdue_owners": row["overdue_owners"] if row else 0,
        "within_days": EXPIRY_WARNING_DAYS,
    }


async def deactivate_expired(conn: Connection, org_id: UUID, today: date) -> dict[str, int]:
    """Deactivate the organization's active memberships whose `access_until` is before
    `today` (the organization's local date), as the system. The last active owner is
    never deactivated: the membership stays and the admins see a banner. Running it again
    changes nothing. The caller's transaction is a `system_tx` for `org_id`."""
    cur = await conn.execute(
        "select id from memberships where organization_id = %s and role = 'owner'"
        " and status = 'active' for update",
        (org_id,),
    )
    owners = {row["id"] for row in await cur.fetchall()}
    cur = await conn.execute(
        sql.SQL(
            "select {} from memberships m join users u on u.id = m.user_id"
            " where m.organization_id = %s and m.status = 'active' and m.access_until < %s"
            " order by m.access_until, m.id for update of m"
        ).format(_COLUMNS),
        (org_id, today),
    )
    deactivated = kept = 0
    for target in await cur.fetchall():
        if target["id"] in owners:
            if len(owners) == 1:
                kept += 1
                continue
            owners.discard(target["id"])
        await _apply_deactivation(
            conn,
            MembershipDeactivated(
                organization_id=org_id,
                membership={**target, "status": "deactivated"},
                actor_user_id=None,
                reason="access_until",
            ),
            "member.deactivated",
        )
        deactivated += 1
    return {"deactivated": deactivated, "last_owner_kept": kept}


async def deactivate_for_offboarding(conn: Connection, org_id: UUID) -> int:
    """Offboarding (#118): every active membership ends, owners included, as the system.
    Each goes through the member-offboarding path: the mailbox hook of #70 removes the
    organization's links (and shreds credentials nothing else uses), and someone left with
    no organization is signed out everywhere. The caller's transaction is a `system_tx`."""
    cur = await conn.execute(
        sql.SQL(
            "select {} from memberships m join users u on u.id = m.user_id"
            " where m.organization_id = %s and m.status = 'active' order by m.id for update of m"
        ).format(_COLUMNS),
        (org_id,),
    )
    targets = list(await cur.fetchall())
    for target in targets:
        await _apply_deactivation(
            conn,
            MembershipDeactivated(
                organization_id=org_id,
                membership={**target, "status": "deactivated"},
                actor_user_id=None,
                reason="org_offboarding",
            ),
            "member.deactivated",
        )
    return len(targets)


async def restore_after_offboarding(conn: Connection, org_id: UUID, since: Any) -> int:
    """A cancelled offboarding (#118): the memberships it ended (by the system, at or after
    `since`) come back with their previous role. Mailbox links and sessions do not: the
    members sign in and connect their mailbox again."""
    cur = await conn.execute(
        """
        update memberships
        set status = 'active', role = coalesce(previous_role, 'member'), deactivated_at = null,
            deactivated_by_user_id = null, previous_role = null
        where organization_id = %s and status = 'deactivated' and deactivated_by_user_id is null
          and deactivated_at >= %s
        returning id
        """,
        (org_id, since),
    )
    restored = [row["id"] for row in await cur.fetchall()]
    for membership_id in restored:
        await log_audit_as(
            conn,
            organization_id=org_id,
            actor_user_id=None,
            actor_type="system",
            request_id=None,
            action="member.reactivated",
            target=("membership", membership_id),
            metadata={"reason": "offboarding_cancelled"},
        )
    return len(restored)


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
            deactivated_by_user_id = null, previous_role = null, access_until = null,
            updated_by_user_id = %s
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
    # A passed end date would deactivate the member again within the hour (#32).
    return {**target, "status": "active", "role": new_role, "access_until": None}


async def reset_link_problem(
    conn: Connection, ctx: OrgContext, member: dict[str, Any], platform_admin_ids: frozenset[UUID]
) -> str | None:
    """Why an admin of this organization may not make a password reset link for the
    member, or None. Only for an active account whose memberships are all in this
    organization: otherwise the link would let this organization's admin into another
    organization (or into the platform admin's account). Owners only for owners.

    Not while the member's mailbox is connected here or their synced mail is here: signed
    in as the member, the admin would read every message in full and could change the
    member's share level, which is the member's own choice (docs/email/visibility.md;
    security review 2026-12-12). The platform admin makes those links."""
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
    if await mail_links.member_has_mail_here(conn, ctx.org.id, member["user_id"]):
        return "reset_member_has_mailbox"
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
