"""Invitation links, admin side (#24). Nothing here sends email (R1): the response carries
the link once, and the admin shares it from their own mail client.

    POST /api/o/{org_slug}/invitations                          (members.invite)
    POST /api/o/{org_slug}/invitations/bulk                     (members.invite)
    GET  /api/o/{org_slug}/invitations                          (members.invite)
    POST /api/o/{org_slug}/invitations/{invitation_id}/rotate   (members.invite)
    POST /api/o/{org_slug}/invitations/{invitation_id}/revoke   (members.invite)
"""

from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import Depends
from pydantic import BaseModel, Field

from crm.auth.deps import get_settings_dep
from crm.core import clock
from crm.core.config import Settings
from crm.security.ratelimit import rate_limit
from crm.tenant import invitations as service
from crm.tenant.context import OrgContextDep
from crm.tenant.endpoints import NO_RECORD_INPUT, org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import org_tx

router = org_router(tags=["invitations"])

SettingsDep = Annotated[Settings, Depends(get_settings_dep)]


def invitation_json(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "email": row["email"],
        "role": row["role"],
        "message": row["message"],
        "require_email_match": row["require_email_match"],
        "expires_at": row["expires_at"].isoformat(),
        "created_at": row["created_at"].isoformat(),
        "created_by": (
            {
                "id": str(row["created_by_user_id"]),
                "name": row["created_by_name"],
                "active": row["created_by_status"] == "active",
            }
            if row["created_by_user_id"]
            else None
        ),
        "state": service.state_of(row, clock.now()),
    }


def other_org_invitation(f: Any) -> dict[str, Any]:
    """Isolation fixture (#20): A's caller names an invitation of organization B."""
    return {"path": {"invitation_id": f.b.invitation.id}}


class CreateBody(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    role: Literal["owner", "admin", "member", "read_only"]
    message: str | None = Field(default=None, max_length=service.MESSAGE_MAX)
    require_email_match: bool = True
    # Replace a pending invitation to the same address (the UI asks first).
    replace: bool = False


@org_endpoint(
    router,
    "POST",
    "/invitations",
    permission="members.invite",
    kind="write",
    isolation=NO_RECORD_INPUT,
    reason="creates an invitation in the caller's own organization; no record ids as input",
    dependencies=[Depends(rate_limit("invite_create"))],
)
async def create(ctx: OrgContextDep, body: CreateBody, settings: SettingsDep) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        row, token = await service.create_invitation(
            conn,
            ctx,
            body.email,
            body.role,
            message=body.message,
            require_email_match=body.require_email_match,
            replace=body.replace,
        )
    # The only place the link (and so the token) ever leaves the server.
    return {
        "invitation": invitation_json(row),
        "url": service.invitation_url(settings.app_base_url, token),
    }


class BulkBody(BaseModel):
    # One address per entry; the client splits pasted text on new lines, commas and
    # semicolons. Invalid and repeated entries are reported back, not rejected.
    emails: list[Annotated[str, Field(max_length=400)]] = Field(
        min_length=1, max_length=service.BULK_MAX
    )
    role: Literal["owner", "admin", "member", "read_only"]
    message: str | None = Field(default=None, max_length=service.MESSAGE_MAX)


@org_endpoint(
    router,
    "POST",
    "/invitations/bulk",
    permission="members.invite",
    kind="write",
    isolation=NO_RECORD_INPUT,
    reason="creates invitations in the caller's own organization; no record ids as input",
    dependencies=[Depends(rate_limit("invite_create"))],
)
async def create_bulk(ctx: OrgContextDep, body: BulkBody, settings: SettingsDep) -> dict[str, Any]:
    """ "Ny period" (#32): invitation links for a pasted list of addresses, one role for
    the batch. Like the single create, the links leave the server only in this response."""
    async with org_tx(ctx) as conn:
        created, skipped = await service.create_invitations_bulk(
            conn, ctx, body.emails, body.role, message=body.message
        )
    return {
        "created": [
            {
                "invitation": invitation_json(row),
                "url": service.invitation_url(settings.app_base_url, token),
            }
            for row, token in created
        ],
        "skipped": skipped,
    }


@org_endpoint(
    router,
    "GET",
    "/invitations",
    permission="members.invite",
    kind="list",
    isolation=NO_RECORD_INPUT,
    reason="lists the caller's own organization's invitations",
)
async def list_invitations(ctx: OrgContextDep) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        rows = await service.list_invitations(conn, ctx)
    return {"invitations": [invitation_json(row) for row in rows]}


@org_endpoint(
    router,
    "POST",
    "/invitations/{invitation_id}/rotate",
    permission="members.invite",
    kind="write",
    isolation=other_org_invitation,
)
async def rotate(ctx: OrgContextDep, invitation_id: UUID, settings: SettingsDep) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        row, token = await service.rotate(conn, ctx, invitation_id)
    return {
        "invitation": invitation_json(row),
        "url": service.invitation_url(settings.app_base_url, token),
    }


@org_endpoint(
    router,
    "POST",
    "/invitations/{invitation_id}/revoke",
    permission="members.invite",
    kind="write",
    isolation=other_org_invitation,
)
async def revoke(ctx: OrgContextDep, invitation_id: UUID) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        row = await service.revoke(conn, ctx, invitation_id)
    return {"invitation": invitation_json(row)}
