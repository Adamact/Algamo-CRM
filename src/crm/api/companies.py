"""Companies (Företag, #34).

GET    /api/o/{org_slug}/companies                     list (name order, `q`, paging)
POST   /api/o/{org_slug}/companies                     create
GET    /api/o/{org_slug}/companies/{company_id}
PATCH  /api/o/{org_slug}/companies/{company_id}        {"changes": [...]} or a full form
DELETE /api/o/{org_slug}/companies/{company_id}        to the Papperskorg
POST   /api/o/{org_slug}/companies/{company_id}/restore
POST   /api/o/{org_slug}/companies/{company_id}/tags   {"tag_id"}
DELETE /api/o/{org_slug}/companies/{company_id}/tags/{tag_id}
"""

from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import Query, Response
from psycopg import errors
from pydantic import BaseModel, ConfigDict, Field, model_validator

from crm.core.errors import ApiError
from crm.kunder import companies as service
from crm.kunder import duplicates
from crm.merge import service as merge_service
from crm.tenant.context import OrgContextDep
from crm.tenant.endpoints import NO_RECORD_INPUT, org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import org_tx

router = org_router(tags=["companies"])


def other_org_company(f: Any) -> dict[str, Any]:
    """Isolation fixture (#20): A's caller names organization B's company."""
    return {"path": {"company_id": f.b.company.id}}


def other_org_company_patch(f: Any) -> dict[str, Any]:
    return {
        "path": {"company_id": f.b.company.id},
        "json": {"changes": [{"field": "city", "expected": None, "value": "Umeå"}]},
    }


def other_org_company_tag(f: Any) -> dict[str, Any]:
    """B's company and B's tag; A's caller may touch neither."""
    return {"path": {"company_id": f.b.company.id}, "json": {"tag_id": str(f.b.company.tag_id)}}


def other_org_company_tag_path(f: Any) -> dict[str, Any]:
    return {"path": {"company_id": f.b.company.id, "tag_id": f.b.company.tag_id}}


class CompanyValues(BaseModel):
    # Unknown keys (an `organization_id`, say) are ignored: the organization is the URL's.
    model_config = ConfigDict(extra="ignore")

    name: str | None = Field(default=None, max_length=500)
    org_number: str | None = Field(default=None, max_length=40)
    domain: str | None = Field(default=None, max_length=300)
    website_url: str | None = Field(default=None, max_length=500)
    industry: str | None = Field(default=None, max_length=63)
    status: str | None = Field(default=None, max_length=63)
    lead_source: str | None = Field(default=None, max_length=63)
    lead_source_detail: str | None = Field(default=None, max_length=1000)
    phone: str | None = Field(default=None, max_length=40)
    address_line1: str | None = Field(default=None, max_length=300)
    address_line2: str | None = Field(default=None, max_length=300)
    postal_code: str | None = Field(default=None, max_length=20)
    city: str | None = Field(default=None, max_length=200)
    country: str | None = Field(default=None, max_length=2)
    linkedin_url: str | None = Field(default=None, max_length=500)
    description: str | None = Field(default=None, max_length=10_000)
    owner_user_id: UUID | None = None
    # The organization's custom fields (#47): {key or cf_key: value}.
    custom_fields: dict[str, Any] | None = None


class CreateBody(CompanyValues):
    confirm_personal_number: bool = False
    # "Skapa ändå" (#42): the strong and soft duplicate candidates the user has seen.
    acknowledged_duplicate_ids: list[UUID] = Field(default_factory=list, max_length=20)


class Change(BaseModel):
    field: str = Field(max_length=63)
    expected: Any = None
    value: Any = None


class PatchBody(BaseModel):
    """Inline edit (`changes`) or a full form (`values` + `expected_updated_at`)."""

    changes: list[Change] | None = Field(default=None, min_length=1, max_length=30)
    values: CompanyValues | None = None
    expected_updated_at: datetime | None = None
    confirm_personal_number: bool = False

    @model_validator(mode="after")
    def _one_kind(self) -> "PatchBody":
        if (self.changes is None) == (self.values is None):
            raise ValueError("send either changes or values")
        if self.values is not None and self.expected_updated_at is None:
            raise ValueError("a full form needs expected_updated_at")
        return self


class TagBody(BaseModel):
    tag_id: UUID


def _org_number_race(error: errors.UniqueViolation) -> ApiError:
    """Two saves of the same org.nr at the same moment: the partial unique index decides."""
    if error.diag.constraint_name == "companies_organization_org_number_key":
        return ApiError(409, "org_number_taken")
    return ApiError(409, "conflict")


async def _one(ctx: OrgContextDep, company_id: UUID) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        # Deleted companies too: their page shows the Papperskorg banner (#39).
        row = await service.live_company(conn, ctx, company_id, include_deleted=True)
        [company] = await service.present(conn, ctx, [row])
    return company


@org_endpoint(
    router,
    "GET",
    "/companies",
    permission="records.read",
    kind="list",
    isolation=NO_RECORD_INPUT,
    reason="lists the caller's own organization's companies",
)
async def list_companies(
    ctx: OrgContextDep,
    q: Annotated[str | None, Query(max_length=200)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        items, total = await service.list_companies(conn, ctx, q=q, limit=limit, offset=offset)
    return {"companies": items, "total": total, "limit": limit, "offset": offset}


@org_endpoint(
    router,
    "POST",
    "/companies",
    permission="records.write",
    kind="write",
    isolation=NO_RECORD_INPUT,
    reason="creates a company in the caller's own organization; no record ids as input",
)
async def create_company(
    ctx: OrgContextDep, body: CreateBody, response: Response
) -> dict[str, Any]:
    values = body.model_dump(
        exclude_unset=True, exclude={"confirm_personal_number", "acknowledged_duplicate_ids"}
    )
    try:
        async with org_tx(ctx) as conn:
            row = await service.create_company(
                conn,
                ctx,
                values,
                confirm_personal_number=body.confirm_personal_number,
                acknowledged_duplicate_ids=body.acknowledged_duplicate_ids,
            )
            [company] = await service.present(conn, ctx, [row])
    except errors.UniqueViolation as error:
        conflict = _org_number_race(error)
        async with org_tx(ctx, audit=False) as conn:
            raise await duplicates.with_candidates(conn, ctx, conflict, "company", values) from None
    response.status_code = 201
    return {"company": company}


@org_endpoint(
    router,
    "GET",
    "/companies/{company_id}",
    permission="records.read",
    kind="read",
    isolation=other_org_company,
)
async def get_company(ctx: OrgContextDep, company_id: UUID) -> dict[str, Any]:
    record = await _one(ctx, company_id)
    if record.get("deleted_at"):
        # Merged (#62): the page redirects to where it ended up.
        async with org_tx(ctx) as conn:
            survivor = await merge_service.resolve_survivor(conn, ctx.org.id, "company", company_id)
        if survivor is not None:
            return {"company": record, "redirect_to": str(survivor)}
    return {"company": record}


@org_endpoint(
    router,
    "PATCH",
    "/companies/{company_id}",
    permission="records.write",
    kind="write",
    isolation=other_org_company_patch,
)
async def update_company(ctx: OrgContextDep, company_id: UUID, body: PatchBody) -> dict[str, Any]:
    try:
        async with org_tx(ctx) as conn:
            if body.changes is not None:
                row = await service.update_company_fields(
                    conn,
                    ctx,
                    company_id,
                    [(c.field, c.expected, c.value) for c in body.changes],
                    confirm_personal_number=body.confirm_personal_number,
                )
            else:
                assert body.values is not None and body.expected_updated_at is not None  # noqa: S101
                row = await service.update_company_form(
                    conn,
                    ctx,
                    company_id,
                    body.values.model_dump(exclude_unset=True),
                    body.expected_updated_at,
                    confirm_personal_number=body.confirm_personal_number,
                )
            [company] = await service.present(conn, ctx, [row])
    except errors.UniqueViolation as error:
        raise _org_number_race(error) from None
    return {"company": company}


@org_endpoint(
    router,
    "DELETE",
    "/companies/{company_id}",
    permission="records.delete",
    kind="write",
    isolation=other_org_company,
)
async def delete_company(ctx: OrgContextDep, company_id: UUID) -> Response:
    async with org_tx(ctx) as conn:
        await service.delete_company(conn, ctx, company_id)
    return Response(status_code=204)


@org_endpoint(
    router,
    "POST",
    "/companies/{company_id}/restore",
    permission="records.restore_own",
    kind="write",
    isolation=other_org_company,
)
async def restore_company(ctx: OrgContextDep, company_id: UUID) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        await service.restore_company(conn, ctx, company_id)
    return {"company": await _one(ctx, company_id)}


@org_endpoint(
    router,
    "POST",
    "/companies/{company_id}/tags",
    permission="records.write",
    kind="write",
    isolation=other_org_company_tag,
)
async def add_tag(ctx: OrgContextDep, company_id: UUID, body: TagBody) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        await service.set_company_tag(conn, ctx, company_id, body.tag_id, present=True)
    return {"company": await _one(ctx, company_id)}


@org_endpoint(
    router,
    "DELETE",
    "/companies/{company_id}/tags/{tag_id}",
    permission="records.write",
    kind="write",
    isolation=other_org_company_tag_path,
)
async def remove_tag(ctx: OrgContextDep, company_id: UUID, tag_id: UUID) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        await service.set_company_tag(conn, ctx, company_id, tag_id, present=False)
    return {"company": await _one(ctx, company_id)}
