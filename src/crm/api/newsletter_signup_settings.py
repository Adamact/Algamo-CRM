"""Inställningar → Nyhetsbrev → Anmälningsformulär (#143): admins only (org.settings.update).
The settings tab is #147.

    GET   /api/o/{org_slug}/settings/newsletter/signup-endpoints
    POST  /api/o/{org_slug}/settings/newsletter/signup-endpoints               {endpoint, secret}
    PATCH /api/o/{org_slug}/settings/newsletter/signup-endpoints/{endpoint_id}
    POST  /api/o/{org_slug}/settings/newsletter/signup-endpoints/{endpoint_id}/rotate-secret
                                                                               {endpoint, secret}
    GET   /api/o/{org_slug}/settings/newsletter/signup-endpoints/{endpoint_id}/signups (last 50)

The secret is in the answer of a create and of "Skapa ny hemlighet" only. Changes to the
name, consent text, template, redirect URL and "Aktiv" are in the field history; creation,
changes and renewals are audited (`newsletter.signup_endpoint_created`,
`newsletter.signup_endpoint_updated`, `newsletter.signup_secret_rotated`). The signup log
shows time, status, reason and the contact, never an address.
"""

from typing import Annotated, Any
from uuid import UUID

from fastapi import Depends
from pydantic import BaseModel, ConfigDict, Field

from crm.auth.deps import get_settings_dep
from crm.auth.permissions import can, forbidden
from crm.core.config import Settings
from crm.core.errors import ApiError
from crm.newsletter import signup_endpoints as endpoints
from crm.security.keyring import Keyring, keyring_or_unavailable
from crm.tenant.context import OrgContextDep
from crm.tenant.endpoints import NO_RECORD_INPUT, org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import Connection, org_tx

router = org_router(tags=["newsletter"])

SettingsDep = Annotated[Settings, Depends(get_settings_dep)]
RECENT = 50


def _keyring(settings: Settings) -> Keyring:
    return keyring_or_unavailable(settings, "newsletter signup secrets")


class CreateBody(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str = Field(max_length=200)
    consent_text: str | None = Field(default=None, max_length=4000)
    doi_template_ref: str = Field(max_length=200)
    redirect_url: str = Field(max_length=1000)
    is_active: bool = True


class UpdateBody(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str | None = Field(default=None, max_length=200)
    consent_text: str | None = Field(default=None, max_length=4000)
    doi_template_ref: str | None = Field(default=None, max_length=200)
    redirect_url: str | None = Field(default=None, max_length=1000)
    is_active: bool | None = None


def other_org_signup_endpoint(f: Any) -> dict[str, Any]:
    """Isolation fixture (#20): A's admin names organization B's signup endpoint."""
    return {"path": {"endpoint_id": f.b.newsletter_signup_endpoint.id}, "json": {"name": "Ändrad"}}


def other_org_signup_endpoint_read(f: Any) -> dict[str, Any]:
    return {"path": {"endpoint_id": f.b.newsletter_signup_endpoint.id}}


async def _recent(conn: Connection, org_id: UUID, endpoint_id: UUID) -> list[dict[str, Any]]:
    cur = await conn.execute(
        "select s.id, s.status, s.error, s.received_at, s.processed_at, s.person_id,"
        " nullif(concat_ws(' ', p.first_name, p.last_name), '') as person_name"
        " from newsletter_signups s left join people p"
        " on p.organization_id = s.organization_id and p.id = s.person_id"
        " and p.deleted_at is null"
        " where s.organization_id = %s and s.endpoint_id = %s"
        " order by s.received_at desc, s.id limit %s",
        (org_id, endpoint_id, RECENT),
    )
    return [
        {
            "id": str(row["id"]),
            "status": row["status"],
            "error": row["error"],
            "received_at": row["received_at"].isoformat(),
            "processed_at": row["processed_at"].isoformat() if row["processed_at"] else None,
            "person_id": str(row["person_id"]) if row["person_id"] else None,
            "person_name": row["person_name"],
        }
        for row in await cur.fetchall()
    ]


@org_endpoint(
    router,
    "GET",
    "/settings/newsletter/signup-endpoints",
    permission="org.settings.update",
    kind="read",
    isolation=NO_RECORD_INPUT,
    reason="lists the caller's own organization's signup endpoints",
)
async def list_signup_endpoints(ctx: OrgContextDep, settings: SettingsDep) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        rows = await endpoints.list_endpoints(conn, ctx.org.id)
    return {"endpoints": [endpoints.present(row, settings.app_base_url) for row in rows]}


@org_endpoint(
    router,
    "POST",
    "/settings/newsletter/signup-endpoints",
    permission="org.settings.update",
    kind="write",
    isolation=NO_RECORD_INPUT,
    reason="creates a signup endpoint in the caller's own organization",
    status_code=201,
)
async def create_signup_endpoint(
    ctx: OrgContextDep, settings: SettingsDep, body: CreateBody
) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        row, secret = await endpoints.create_endpoint(
            conn, ctx, _keyring(settings), body.model_dump()
        )
    return {"endpoint": endpoints.present(row, settings.app_base_url), "secret": secret}


@org_endpoint(
    router,
    "PATCH",
    "/settings/newsletter/signup-endpoints/{endpoint_id}",
    permission="org.settings.update",
    kind="write",
    isolation=other_org_signup_endpoint,
)
async def update_signup_endpoint(
    ctx: OrgContextDep, settings: SettingsDep, endpoint_id: UUID, body: UpdateBody
) -> dict[str, Any]:
    values = {name: getattr(body, name) for name in body.model_fields_set}
    async with org_tx(ctx) as conn:
        row = await endpoints.update_endpoint(conn, ctx, endpoint_id, values)
    return {"endpoint": endpoints.present(row, settings.app_base_url)}


@org_endpoint(
    router,
    "POST",
    "/settings/newsletter/signup-endpoints/{endpoint_id}/rotate-secret",
    permission="org.settings.update",
    kind="write",
    isolation=other_org_signup_endpoint_read,
)
async def rotate_signup_endpoint_secret(
    ctx: OrgContextDep, settings: SettingsDep, endpoint_id: UUID
) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        row, secret = await endpoints.rotate_secret(conn, ctx, _keyring(settings), endpoint_id)
    return {"endpoint": endpoints.present(row, settings.app_base_url), "secret": secret}


@org_endpoint(
    router,
    "GET",
    "/settings/newsletter/signup-endpoints/{endpoint_id}/signups",
    # The endpoint is looked up first, so another organization's id is 404 for anyone;
    # then only admins read the log.
    permission="records.read",
    kind="read",
    isolation=other_org_signup_endpoint_read,
)
async def list_newsletter_signups(ctx: OrgContextDep, endpoint_id: UUID) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        if await endpoints.get_endpoint(conn, ctx.org.id, endpoint_id) is None:
            raise ApiError(404, "not_found")
        if not can(ctx, "org.settings.update"):
            raise forbidden()
        return {"signups": await _recent(conn, ctx.org.id, endpoint_id)}
