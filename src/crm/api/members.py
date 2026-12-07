"""Members of an organization (#26).

GET   /api/o/{org_slug}/members?status=active|deactivated|all   (members.read)
GET   /api/o/{org_slug}/members/expiry                          (members.manage)
PATCH /api/o/{org_slug}/members/{membership_id}                 (members.manage)
POST  /api/o/{org_slug}/members/{membership_id}/deactivate      (members.manage)
POST  /api/o/{org_slug}/members/{membership_id}/reactivate      (members.manage)
POST  /api/o/{org_slug}/members/{membership_id}/reset-link      (members.manage)
POST  /api/o/{org_slug}/members/leave                           (any member)
"""

from datetime import date
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import Depends
from pydantic import BaseModel, Field

from crm.auth import password_reset
from crm.auth.deps import get_settings_dep
from crm.auth.permissions import can
from crm.core.config import Settings
from crm.tenant import members as service
from crm.tenant.context import OrgContextDep
from crm.tenant.endpoints import NO_RECORD_INPUT, org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import org_tx

router = org_router(tags=["members"])

SettingsDep = Annotated[Settings, Depends(get_settings_dep)]

Role = Literal["owner", "admin", "member", "read_only"]


def _member(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "user_id": str(row["user_id"]),
        "name": row["name"],
        "email": row["email"],
        "title": row["title"],
        "role": row["role"],
        "status": row["status"],
        "joined_at": row["joined_at"].isoformat(),
        "last_seen_at": row["last_seen_at"].isoformat() if row["last_seen_at"] else None,
        "previous_role": row["previous_role"],
        # "Åtkomst till och med" (#32): the last day with access, or null.
        "access_until": row["access_until"].isoformat() if row["access_until"] else None,
        "owned_records": row.get("owned_records", 0),
        "is_self": row.get("is_self", False),
        # "Senaste överlämning" (#31): the latest handover this member received.
        "last_handover": _handover(row.get("last_handover")),
        # Whether the caller may make a password reset link for this member (admins only,
        # members of this organization alone).
        "can_reset_password": row.get("can_reset_password", False),
    }


def _handover(row: dict[str, Any] | None) -> dict[str, Any] | None:
    if not row:
        return None
    return {
        "at": row["occurred_at"].isoformat(),
        "from_user_id": row["from_user_id"],
        "note": row["note"],
        "record_count": row["record_count"],
    }


def other_org_membership(f: Any) -> dict[str, Any]:
    """Isolation fixture (#20): A's caller names a membership of organization B."""
    return {"path": {"membership_id": f.b.membership.id}, "json": {"title": "Kapad"}}


def other_org_membership_no_body(f: Any) -> dict[str, Any]:
    return {"path": {"membership_id": f.b.membership.id}}


@org_endpoint(
    router,
    "GET",
    "/members",
    permission="members.read",
    kind="list",
    isolation=NO_RECORD_INPUT,
    reason="lists the caller's own organization's members; no record ids as input",
)
async def list_members(
    ctx: OrgContextDep,
    settings: SettingsDep,
    status: Literal["active", "deactivated", "all"] = "active",
) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        rows = await service.list_members(conn, ctx, status)
        if can(ctx, "members.manage"):
            for row in rows:
                problem = await service.reset_link_problem(
                    conn, ctx, row, settings.platform_admin_ids
                )
                row["can_reset_password"] = problem is None
    return {"members": [_member(row) for row in rows]}


@org_endpoint(
    router,
    "GET",
    "/members/expiry",
    permission="members.manage",
    kind="read",
    isolation=NO_RECORD_INPUT,
    reason="counts the caller's own organization's memberships; no record ids as input",
)
async def membership_expiry(ctx: OrgContextDep) -> dict[str, int]:
    """For the admin banner (#32): how many memberships end within 14 days."""
    async with org_tx(ctx) as conn:
        return await service.expiry_summary(conn, ctx)


class MemberPatch(BaseModel):
    role: Role | None = None
    title: str | None = Field(default=None, max_length=100)
    # null clears the end date.
    access_until: date | None = None


@org_endpoint(
    router,
    "PATCH",
    "/members/{membership_id}",
    permission="members.manage",
    kind="write",
    isolation=other_org_membership,
)
async def update_member(
    ctx: OrgContextDep, membership_id: UUID, body: MemberPatch
) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        if "title" in body.model_fields_set:
            await service.change_title(conn, ctx, membership_id, body.title)
        if "access_until" in body.model_fields_set:
            await service.set_access_until(conn, ctx, membership_id, body.access_until)
        if body.role is not None:
            await service.change_role(conn, ctx, membership_id, body.role)
        rows = await service.list_members(conn, ctx, "all")
    [row] = [r for r in rows if r["id"] == membership_id]
    return _member(row)


@org_endpoint(
    router,
    "POST",
    "/members/{membership_id}/deactivate",
    permission="members.manage",
    kind="write",
    isolation=other_org_membership_no_body,
)
async def deactivate_member(ctx: OrgContextDep, membership_id: UUID) -> dict[str, bool]:
    async with org_tx(ctx) as conn:
        await service.deactivate(conn, ctx, membership_id)
    return {"ok": True}


class ReactivateBody(BaseModel):
    role: Role | None = None


@org_endpoint(
    router,
    "POST",
    "/members/{membership_id}/reactivate",
    permission="members.manage",
    kind="write",
    isolation=other_org_membership_no_body,
)
async def reactivate_member(
    ctx: OrgContextDep, membership_id: UUID, body: ReactivateBody | None = None
) -> dict[str, bool]:
    async with org_tx(ctx) as conn:
        await service.reactivate(conn, ctx, membership_id, body.role if body else None)
    return {"ok": True}


@org_endpoint(
    router,
    "POST",
    "/members/{membership_id}/reset-link",
    permission="members.manage",
    kind="write",
    isolation=other_org_membership_no_body,
)
async def member_reset_link(
    ctx: OrgContextDep, membership_id: UUID, settings: SettingsDep
) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        token = await service.create_reset_link(
            conn, ctx, membership_id, settings.platform_admin_ids
        )
    return {
        "url": password_reset.reset_url(settings.app_base_url, token),
        "expires_in_minutes": int(password_reset.LIFETIME.total_seconds() // 60),
    }


@org_endpoint(
    router,
    "POST",
    "/members/leave",
    permission="records.read",
    kind="write",
    isolation=NO_RECORD_INPUT,
    reason="acts on the caller's own membership only",
)
async def leave(ctx: OrgContextDep) -> dict[str, bool]:
    async with org_tx(ctx) as conn:
        await service.leave(conn, ctx)
    return {"ok": True}
