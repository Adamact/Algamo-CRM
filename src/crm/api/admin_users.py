"""Platform admin: users. Everyone else gets 404, as for /api/admin/organizations.
Nothing is emailed (R1): invitation and reset links are returned once, for the admin to
share. No record data from any organization is read here (#17).

GET  /api/admin/users                                      every user with their memberships
POST /api/admin/organizations/{organization_id}/invitations  invite an address, any role
POST /api/admin/users/{user_id}/reset-link                 single-use reset link (60 min)
POST /api/admin/users/{user_id}/deactivate                 deactivate, sign out everywhere
POST /api/admin/users/{user_id}/reactivate                 reactivate
"""

from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from crm.api.admin_organizations import PlatformAdmin
from crm.api.invitations import invitation_json
from crm.auth import password_reset
from crm.auth.deps import get_settings_dep
from crm.core.config import Settings
from crm.core.db import Database, get_db
from crm.core.logging import request_id_var
from crm.tenant import admin_users as service
from crm.tenant.invitations import MESSAGE_MAX, invitation_url

router = APIRouter(prefix="/admin", tags=["admin"])

Db = Annotated[Database, Depends(get_db)]
SettingsDep = Annotated[Settings, Depends(get_settings_dep)]


def _user(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "email": row["email"],
        "name": row["display_name"],
        "active": row["is_active"],
        "has_password": row["has_password"],
        "has_microsoft": row["has_microsoft"],
        "has_google": row["has_google"],
        "last_login_at": service.iso(row["last_login_at"]),
        "created_at": row["created_at"].isoformat(),
        "memberships": [
            {
                "organization_id": str(m["organization_id"]),
                "organization_name": m["organization_name"],
                "organization_slug": m["organization_slug"],
                "role": m["role"],
                "status": m["status"],
            }
            for m in row["memberships"]
        ],
    }


@router.get("/users")
async def users(_admin: PlatformAdmin, db: Db) -> dict[str, Any]:
    return {"users": [_user(row) for row in await service.list_users(db)]}


class InviteBody(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    role: Literal["owner", "admin", "member", "read_only"]
    message: str | None = Field(default=None, max_length=MESSAGE_MAX)
    require_email_match: bool = True
    replace: bool = False


@router.post("/organizations/{organization_id}/invitations", status_code=201)
async def invite(
    organization_id: UUID,
    body: InviteBody,
    admin: PlatformAdmin,
    db: Db,
    settings: SettingsDep,
) -> dict[str, Any]:
    created = await service.invite(
        db,
        admin_id=admin.id,
        organization_id=organization_id,
        email=body.email,
        role=body.role,
        message=body.message,
        require_email_match=body.require_email_match,
        replace=body.replace,
        request_id=request_id_var.get(),
    )
    return {
        "invitation": invitation_json(created.invitation),
        "url": invitation_url(settings.app_base_url, created.token),
        "organization": {
            "id": str(organization_id),
            "name": created.organization_name,
            "slug": created.organization_slug,
            "time_zone": created.organization_time_zone,
        },
    }


@router.post("/users/{user_id}/reset-link")
async def reset_link(
    user_id: UUID, admin: PlatformAdmin, db: Db, settings: SettingsDep
) -> dict[str, Any]:
    token = await service.reset_link(db, admin_id=admin.id, user_id=user_id)
    return {
        "url": password_reset.reset_url(settings.app_base_url, token),
        "expires_in_minutes": int(password_reset.LIFETIME.total_seconds() // 60),
    }


@router.post("/users/{user_id}/deactivate")
async def deactivate(user_id: UUID, admin: PlatformAdmin, db: Db) -> dict[str, bool]:
    await service.set_active(db, admin_id=admin.id, user_id=user_id, active=False)
    return {"ok": True}


@router.post("/users/{user_id}/reactivate")
async def reactivate(user_id: UUID, admin: PlatformAdmin, db: Db) -> dict[str, bool]:
    await service.set_active(db, admin_id=admin.id, user_id=user_id, active=True)
    return {"ok": True}
