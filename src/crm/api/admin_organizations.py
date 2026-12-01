"""Platform admin: organizations (#28). Everyone else gets 404, as if the routes did not
exist; the platform admin is identified by `PLATFORM_ADMIN_USER_IDS` only (#17).

GET  /api/admin/organizations                     list: names and member counts, no record data
POST /api/admin/organizations                     create (crm.tenant.org_creation)
GET  /api/admin/organizations/slug-availability   whether a new organization may use a slug
"""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field

from crm.auth.deps import CurrentUser, get_settings_dep, require_user
from crm.auth.platform_admin import is_platform_admin
from crm.core.config import Settings
from crm.core.db import Database, get_db
from crm.core.errors import ApiError
from crm.core.logging import request_id_var
from crm.tenant.org_creation import (
    NewOrganization,
    check_slug,
    create_organization,
    list_organizations,
)

router = APIRouter(prefix="/admin/organizations", tags=["admin"])


async def require_platform_admin(
    user: Annotated[CurrentUser, Depends(require_user)],
    settings: Annotated[Settings, Depends(get_settings_dep)],
) -> CurrentUser:
    if not is_platform_admin(user.id, settings):
        raise ApiError(404, "not_found")
    return user


PlatformAdmin = Annotated[CurrentUser, Depends(require_platform_admin)]
Db = Annotated[Database, Depends(get_db)]


@router.get("")
async def organizations(_admin: PlatformAdmin, db: Db) -> dict[str, Any]:
    rows = await list_organizations(db)
    return {
        "organizations": [
            {
                "id": str(row["id"]),
                "name": row["name"],
                "slug": row["slug"],
                "kind": row["kind"],
                "default_locale": row["default_locale"],
                "active_members": row["active_members"],
                "created_at": row["created_at"].isoformat(),
                "archived": row["archived_at"] is not None,
            }
            for row in rows
        ]
    }


@router.get("/slug-availability")
async def slug_availability(
    _admin: PlatformAdmin,
    db: Db,
    slug: Annotated[str, Query(max_length=60)] = "",
    name: Annotated[str, Query(max_length=100)] = "",
) -> dict[str, Any]:
    """With `name` only: a suggestion from slugify; with `slug`: whether it may be used."""
    return await check_slug(db, slug=slug, name=name)


class CreateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(max_length=100)
    slug: str = Field(max_length=60)
    kind: str = "company"
    locale: str = "sv"
    template: str = "empty"
    owner_email: str | None = Field(default=None, max_length=254)
    admin_is_owner: bool = False


@router.post("", status_code=201)
async def create(
    body: CreateBody,
    admin: PlatformAdmin,
    db: Db,
    settings: Annotated[Settings, Depends(get_settings_dep)],
) -> dict[str, Any]:
    created = await create_organization(
        db,
        NewOrganization(**body.model_dump()),
        admin_user_id=admin.id,
        request_id=request_id_var.get(),
    )
    return {
        "organization": {
            "id": str(created.id),
            "name": created.name,
            "slug": created.slug,
            "kind": created.kind,
            "default_locale": created.default_locale,
            "template": created.template,
        },
        "owner_membership": created.owner_membership,
        "invitation": (
            {
                "id": str(created.invitation_id),
                "email": created.invitation_email,
                "role": "owner",
                "expires_at": (
                    created.invitation_expires_at.isoformat()
                    if created.invitation_expires_at
                    else None
                ),
                "url": created.invitation_link(settings.app_base_url),
            }
            if created.invitation_token
            else None
        ),
    }
