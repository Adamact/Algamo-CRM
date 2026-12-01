"""Contact persons (Kontaktpersoner, #36).

    GET    /api/o/{org_slug}/people                              list (`q`, `company_id`)
    POST   /api/o/{org_slug}/people                              create, with `emails`
    GET    /api/o/{org_slug}/people/{person_id}
    PATCH  /api/o/{org_slug}/people/{person_id}                  `changes` or a full form
    DELETE /api/o/{org_slug}/people/{person_id}                  to the Papperskorg
    POST   /api/o/{org_slug}/people/{person_id}/restore
    POST   /api/o/{org_slug}/people/{person_id}/emails           {"email", "label"?, "is_primary"?}
    PATCH  /api/o/{org_slug}/people/{person_id}/emails/{email_id}
    DELETE /api/o/{org_slug}/people/{person_id}/emails/{email_id}
    POST   /api/o/{org_slug}/people/{person_id}/tags             {"tag_id"}
    DELETE /api/o/{org_slug}/people/{person_id}/tags/{tag_id}

Nothing here sends or drafts e-mail (R1).
"""

from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import Query, Response
from psycopg import errors
from pydantic import BaseModel, ConfigDict, Field, model_validator

from crm.core.errors import ApiError
from crm.kunder import duplicates
from crm.kunder import people as service
from crm.merge import service as merge_service
from crm.tenant.context import OrgContextDep
from crm.tenant.endpoints import NO_RECORD_INPUT, org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import org_tx

router = org_router(tags=["people"])


def other_org_person(f: Any) -> dict[str, Any]:
    """Isolation fixture (#20): A's caller names organization B's person."""
    return {"path": {"person_id": f.b.person.id}}


def other_org_person_patch(f: Any) -> dict[str, Any]:
    return {
        "path": {"person_id": f.b.person.id},
        "json": {"changes": [{"field": "job_title", "expected": None, "value": "Ekonomichef"}]},
    }


def other_org_person_email_add(f: Any) -> dict[str, Any]:
    return {"path": {"person_id": f.b.person.id}, "json": {"email": "ny.adress@example.com"}}


def other_org_person_email(f: Any) -> dict[str, Any]:
    return {
        "path": {"person_id": f.b.person.id, "email_id": f.b.person.email_id},
        "json": {"label": "work"},
    }


def other_org_person_tag(f: Any) -> dict[str, Any]:
    return {"path": {"person_id": f.b.person.id}, "json": {"tag_id": str(f.b.person.tag_id)}}


def other_org_person_tag_path(f: Any) -> dict[str, Any]:
    return {"path": {"person_id": f.b.person.id, "tag_id": f.b.person.tag_id}}


class PersonValues(BaseModel):
    # Unknown keys (an `organization_id`, say) are ignored: the organization is the URL's.
    model_config = ConfigDict(extra="ignore")

    first_name: str | None = Field(default=None, max_length=200)
    last_name: str | None = Field(default=None, max_length=200)
    job_title: str | None = Field(default=None, max_length=300)
    company_id: UUID | None = None
    linkedin_url: str | None = Field(default=None, max_length=500)
    phone: str | None = Field(default=None, max_length=40)
    mobile_phone: str | None = Field(default=None, max_length=40)
    outreach_status: str | None = Field(default=None, max_length=63)
    preferred_language: Literal["sv", "en"] | None = None
    description: str | None = Field(default=None, max_length=10_000)
    owner_user_id: UUID | None = None
    # The organization's custom fields (#47): {key or cf_key: value}.
    custom_fields: dict[str, Any] | None = None


class EmailIn(BaseModel):
    email: str = Field(max_length=400)
    label: Literal["work", "personal"] | None = None
    is_primary: bool = False


class CreateBody(PersonValues):
    emails: list[EmailIn] = Field(default_factory=list, max_length=20)
    # "Skapa ändå" (#42): the strong and soft duplicate candidates the user has seen.
    acknowledged_duplicate_ids: list[UUID] = Field(default_factory=list, max_length=20)


class Change(BaseModel):
    field: str = Field(max_length=63)
    expected: Any = None
    value: Any = None


class PatchBody(BaseModel):
    """Inline edit (`changes`) or a full form (`values` + `expected_updated_at`)."""

    changes: list[Change] | None = Field(default=None, min_length=1, max_length=30)
    values: PersonValues | None = None
    expected_updated_at: datetime | None = None

    @model_validator(mode="after")
    def _one_kind(self) -> "PatchBody":
        if (self.changes is None) == (self.values is None):
            raise ValueError("send either changes or values")
        if self.values is not None and self.expected_updated_at is None:
            raise ValueError("a full form needs expected_updated_at")
        return self


class EmailPatch(BaseModel):
    email: str | None = Field(default=None, max_length=400)
    label: Literal["work", "personal"] | None = None
    is_primary: bool | None = None


class TagBody(BaseModel):
    tag_id: UUID


def _unique_race(error: errors.UniqueViolation) -> ApiError:
    """Two saves of one address (or two primaries) at the same moment: the index decides."""
    if error.diag.constraint_name == "person_emails_organization_email_key":
        return ApiError(409, "email_taken")
    return ApiError(409, "conflict")


async def _one(ctx: OrgContextDep, person_id: UUID) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        # Deleted people too: their page shows the Papperskorg banner (#39).
        row = await service.live_person(conn, ctx, person_id, include_deleted=True)
        [person] = await service.present(conn, ctx, [row])
    return person


@org_endpoint(
    router,
    "GET",
    "/people",
    permission="records.read",
    kind="list",
    isolation=NO_RECORD_INPUT,
    reason="lists the caller's own organization's people; company_id only filters",
)
async def list_people(
    ctx: OrgContextDep,
    q: Annotated[str | None, Query(max_length=200)] = None,
    company_id: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        items, total = await service.list_people(
            conn, ctx, q=q, company_id=company_id, limit=limit, offset=offset
        )
    return {"people": items, "total": total, "limit": limit, "offset": offset}


@org_endpoint(
    router,
    "POST",
    "/people",
    permission="records.write",
    kind="write",
    isolation=NO_RECORD_INPUT,
    reason="creates a person in the caller's own organization; a company_id is checked",
)
async def create_person(ctx: OrgContextDep, body: CreateBody, response: Response) -> dict[str, Any]:
    values = body.model_dump(exclude_unset=True, exclude={"emails", "acknowledged_duplicate_ids"})
    try:
        async with org_tx(ctx) as conn:
            row = await service.create_person(
                conn,
                ctx,
                values,
                [e.model_dump() for e in body.emails],
                acknowledged_duplicate_ids=body.acknowledged_duplicate_ids,
            )
            [person] = await service.present(conn, ctx, [row])
    except errors.UniqueViolation as error:
        conflict = _unique_race(error)
        probe = {**values, "emails": [e.email for e in body.emails]}
        async with org_tx(ctx, audit=False) as conn:
            raise await duplicates.with_candidates(conn, ctx, conflict, "person", probe) from None
    response.status_code = 201
    return {"person": person}


@org_endpoint(
    router,
    "GET",
    "/people/{person_id}",
    permission="records.read",
    kind="read",
    isolation=other_org_person,
)
async def get_person(ctx: OrgContextDep, person_id: UUID) -> dict[str, Any]:
    record = await _one(ctx, person_id)
    if record.get("deleted_at"):
        # Merged (#62): the page redirects to where it ended up.
        async with org_tx(ctx) as conn:
            survivor = await merge_service.resolve_survivor(conn, ctx.org.id, "person", person_id)
        if survivor is not None:
            return {"person": record, "redirect_to": str(survivor)}
    return {"person": record}


@org_endpoint(
    router,
    "PATCH",
    "/people/{person_id}",
    permission="records.write",
    kind="write",
    isolation=other_org_person_patch,
)
async def update_person(ctx: OrgContextDep, person_id: UUID, body: PatchBody) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        if body.changes is not None:
            row = await service.update_person_fields(
                conn, ctx, person_id, [(c.field, c.expected, c.value) for c in body.changes]
            )
        else:
            assert body.values is not None and body.expected_updated_at is not None  # noqa: S101
            row = await service.update_person_form(
                conn,
                ctx,
                person_id,
                body.values.model_dump(exclude_unset=True),
                body.expected_updated_at,
            )
        [person] = await service.present(conn, ctx, [row])
    return {"person": person}


@org_endpoint(
    router,
    "DELETE",
    "/people/{person_id}",
    permission="records.delete",
    kind="write",
    isolation=other_org_person,
)
async def delete_person(ctx: OrgContextDep, person_id: UUID) -> Response:
    async with org_tx(ctx) as conn:
        await service.delete_person(conn, ctx, person_id)
    return Response(status_code=204)


@org_endpoint(
    router,
    "POST",
    "/people/{person_id}/restore",
    permission="records.restore_own",
    kind="write",
    isolation=other_org_person,
)
async def restore_person(ctx: OrgContextDep, person_id: UUID) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        await service.restore_person(conn, ctx, person_id)
    return {"person": await _one(ctx, person_id)}


@org_endpoint(
    router,
    "POST",
    "/people/{person_id}/emails",
    permission="records.write",
    kind="write",
    isolation=other_org_person_email_add,
)
async def add_email(ctx: OrgContextDep, person_id: UUID, body: EmailIn) -> dict[str, Any]:
    try:
        async with org_tx(ctx) as conn:
            await service.add_email(
                conn, ctx, person_id, body.email, label=body.label, is_primary=body.is_primary
            )
    except errors.UniqueViolation as error:
        raise _unique_race(error) from None
    return {"person": await _one(ctx, person_id)}


@org_endpoint(
    router,
    "PATCH",
    "/people/{person_id}/emails/{email_id}",
    permission="records.write",
    kind="write",
    isolation=other_org_person_email,
)
async def update_email(
    ctx: OrgContextDep, person_id: UUID, email_id: UUID, body: EmailPatch
) -> dict[str, Any]:
    try:
        async with org_tx(ctx) as conn:
            await service.update_email(
                conn, ctx, person_id, email_id, body.model_dump(exclude_unset=True)
            )
    except errors.UniqueViolation as error:
        raise _unique_race(error) from None
    return {"person": await _one(ctx, person_id)}


@org_endpoint(
    router,
    "DELETE",
    "/people/{person_id}/emails/{email_id}",
    permission="records.write",
    kind="write",
    isolation=other_org_person_email,
)
async def remove_email(ctx: OrgContextDep, person_id: UUID, email_id: UUID) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        await service.remove_email(conn, ctx, person_id, email_id)
    return {"person": await _one(ctx, person_id)}


@org_endpoint(
    router,
    "POST",
    "/people/{person_id}/tags",
    permission="records.write",
    kind="write",
    isolation=other_org_person_tag,
)
async def add_tag(ctx: OrgContextDep, person_id: UUID, body: TagBody) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        await service.set_person_tag(conn, ctx, person_id, body.tag_id, present=True)
    return {"person": await _one(ctx, person_id)}


@org_endpoint(
    router,
    "DELETE",
    "/people/{person_id}/tags/{tag_id}",
    permission="records.write",
    kind="write",
    isolation=other_org_person_tag_path,
)
async def remove_tag(ctx: OrgContextDep, person_id: UUID, tag_id: UUID) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        await service.set_person_tag(conn, ctx, person_id, tag_id, present=False)
    return {"person": await _one(ctx, person_id)}
