"""Email templates (#72). The E-postmallar page is #73; compose (#75) and follow-ups (#92)
render through the same registry and renderer.

GET    /api/o/{org_slug}/email-templates                 `purpose`, `language`, `include_deleted`
GET    /api/o/{org_slug}/email-templates/variables       the **Infoga variabel** catalog
POST   /api/o/{org_slug}/email-templates/preview         {subject, body, contact_id?, deal_id?,
                                                          language?, attempt_number?}
POST   /api/o/{org_slug}/email-templates                 create
GET    /api/o/{org_slug}/email-templates/{template_id}
PATCH  /api/o/{org_slug}/email-templates/{template_id}   {values..., expected_updated_at}
DELETE /api/o/{org_slug}/email-templates/{template_id}   to the Papperskorg
POST   /api/o/{org_slug}/email-templates/{template_id}/restore
POST   /api/o/{org_slug}/email-templates/{template_id}/duplicate
GET    /api/o/{org_slug}/email-templates/{template_id}/history   the timeline entries (#22)

All members read and use templates; writing follows the record permissions (#16).
`attempt_number` ("Används för uppföljning nr", #92) is 1 to 10 for `purpose = 'follow_up'`
and null (every attempt) otherwise; anything else is a 422 `invalid_template`.
"""

from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import Query, Response
from pydantic import BaseModel, ConfigDict, Field

from crm.api.timeline import timeline as entity_timeline
from crm.mail.templates import render_template
from crm.mail.templates import repo as service
from crm.mail.templates.entity import ENTITY
from crm.mail.templates.variables import catalog
from crm.tenant.context import OrgContextDep
from crm.tenant.endpoints import NO_RECORD_INPUT, org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import org_tx
from crm.timeline.service import DEFAULT_LIMIT, MAX_LIMIT

router = org_router(tags=["email-templates"])

Purpose = Literal["outreach", "follow_up", "reply", "other", "quote", "quote_reminder"]
Language = Literal["sv", "en"]
OWN_ORG = "the caller's own organization's templates; no record ids as input"


def other_org_template(f: Any) -> dict[str, Any]:
    """Isolation fixture (#20): A's caller names organization B's template."""
    return {"path": {"template_id": f.b.email_template.id}}


def other_org_template_patch(f: Any) -> dict[str, Any]:
    return {
        "path": {"template_id": f.b.email_template.id},
        "json": {"subject": "Ändrad", "expected_updated_at": "2026-01-01T00:00:00+00:00"},
    }


def other_org_contact_preview(f: Any) -> dict[str, Any]:
    """A preview with organization B's contact."""
    return {
        "path": {},
        "json": {
            "subject": "Hej",
            "body": "Hej {kontakt.fornamn}",
            "contact_id": str(f.b.person.id),
        },
    }


class TemplateBody(BaseModel):
    # Unknown keys (an `organization_id`, say) are ignored: the organization is the URL's.
    model_config = ConfigDict(extra="ignore")

    name: str | None = Field(default=None, max_length=1000)
    purpose: Purpose | None = None
    attempt_number: int | None = None
    language: Language | None = None
    subject: str | None = Field(default=None, max_length=2000)
    body: str | None = Field(default=None, max_length=20000)
    is_default: bool | None = None


class PatchBody(TemplateBody):
    expected_updated_at: datetime


class PreviewBody(BaseModel):
    model_config = ConfigDict(extra="ignore")

    subject: str = Field(default="", max_length=2000)
    body: str = Field(default="", max_length=20000)
    contact_id: UUID | None = None
    deal_id: UUID | None = None
    # The template's language and attempt, for the follow-up variables (#92): the month
    # name of the last outreach's date and the attempt number.
    language: Language | None = None
    attempt_number: int | None = Field(default=None, ge=1, le=service.MAX_ATTEMPT)


def template_out(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "name": row["name"],
        "purpose": row["purpose"],
        "attempt_number": row["attempt_number"],
        "language": row["language"],
        "subject": row["subject"],
        "body": row["body"],
        "is_default": row["is_default"],
        "created_at": row["created_at"].isoformat(),
        "updated_at": row["updated_at"].isoformat(),
        "updated_by_user_id": str(row["updated_by_user_id"]) if row["updated_by_user_id"] else None,
        "deleted_at": row["deleted_at"].isoformat() if row["deleted_at"] else None,
    }


@org_endpoint(
    router,
    "GET",
    "/email-templates",
    permission="records.read",
    kind="read",
    isolation=NO_RECORD_INPUT,
    reason=OWN_ORG,
)
async def list_templates(
    ctx: OrgContextDep,
    purpose: Purpose | None = None,
    language: Language | None = None,
    include_deleted: bool = False,
) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        rows = await service.list_templates(
            conn, ctx, purpose=purpose, language=language, include_deleted=include_deleted
        )
    return {"templates": [template_out(row) for row in rows]}


@org_endpoint(
    router,
    "GET",
    "/email-templates/variables",
    permission="records.read",
    kind="read",
    isolation=NO_RECORD_INPUT,
    reason="the variable catalog is the same for every organization",
)
async def variables(ctx: OrgContextDep) -> dict[str, Any]:
    return {"variables": catalog()}


@org_endpoint(
    router,
    "POST",
    "/email-templates/preview",
    permission="records.read",
    kind="read",
    isolation=other_org_contact_preview,
)
async def preview(ctx: OrgContextDep, body: PreviewBody) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        values = await service.preview_values(
            conn,
            ctx,
            {"name": ctx.user.display_name},
            body.contact_id,
            body.deal_id,
            language=body.language,
            attempt=body.attempt_number,
        )
    rendered = render_template(body.subject, body.body, values)
    return {
        "subject": rendered.subject,
        "body_text": rendered.body_text,
        "body_html": rendered.body_html,
        "missing": list(rendered.missing),
        "unknown": [service.unknown_out(u) for u in rendered.unknown],
    }


@org_endpoint(
    router,
    "POST",
    "/email-templates",
    permission="records.write",
    kind="write",
    isolation=NO_RECORD_INPUT,
    reason="creates a template in the caller's own organization; no record ids as input",
)
async def create_template(
    ctx: OrgContextDep, body: TemplateBody, response: Response
) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        row = await service.create_template(conn, ctx, body.model_dump(exclude_unset=True))
    response.status_code = 201
    return {"template": template_out(row)}


@org_endpoint(
    router,
    "GET",
    "/email-templates/{template_id}",
    permission="records.read",
    kind="read",
    isolation=other_org_template,
)
async def get_template(ctx: OrgContextDep, template_id: UUID) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        return {"template": template_out(await service.live_template(conn, ctx, template_id))}


@org_endpoint(
    router,
    "PATCH",
    "/email-templates/{template_id}",
    permission="records.write",
    kind="write",
    isolation=other_org_template_patch,
)
async def update_template(ctx: OrgContextDep, template_id: UUID, body: PatchBody) -> dict[str, Any]:
    values = body.model_dump(exclude_unset=True, exclude={"expected_updated_at"})
    async with org_tx(ctx) as conn:
        row = await service.update_template(
            conn, ctx, template_id, values, body.expected_updated_at
        )
    return {"template": template_out(row)}


@org_endpoint(
    router,
    "DELETE",
    "/email-templates/{template_id}",
    permission="records.delete",
    kind="write",
    isolation=other_org_template,
)
async def delete_template(ctx: OrgContextDep, template_id: UUID) -> Response:
    async with org_tx(ctx) as conn:
        await service.delete_template(conn, ctx, template_id)
    return Response(status_code=204)


@org_endpoint(
    router,
    "POST",
    "/email-templates/{template_id}/restore",
    permission="records.restore_own",
    kind="write",
    isolation=other_org_template,
)
async def restore_template(ctx: OrgContextDep, template_id: UUID) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        row = await service.restore_template(conn, ctx, template_id)
    return {"template": template_out(row)}


@org_endpoint(
    router,
    "POST",
    "/email-templates/{template_id}/duplicate",
    permission="records.write",
    kind="write",
    isolation=other_org_template,
)
async def duplicate_template(
    ctx: OrgContextDep, template_id: UUID, response: Response
) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        row = await service.duplicate_template(conn, ctx, template_id)
    response.status_code = 201
    return {"template": template_out(row)}


@org_endpoint(
    router,
    "GET",
    "/email-templates/{template_id}/history",
    permission="records.read",
    kind="read",
    isolation=other_org_template,
)
async def template_history(
    ctx: OrgContextDep,
    template_id: UUID,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
) -> dict[str, Any]:
    """The template's field history, deletes and restores, as the timeline (#22) shows."""
    return await entity_timeline(ctx, ENTITY, template_id, cursor, limit)
