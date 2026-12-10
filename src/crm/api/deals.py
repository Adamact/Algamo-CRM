"""Pipelines and deals (Affärer, #37).

    GET    /api/o/{org_slug}/pipelines                       pipelines with their stages
    GET    /api/o/{org_slug}/deals                           list (q, pipeline, company, contact)
    POST   /api/o/{org_slug}/deals                           create
    GET    /api/o/{org_slug}/deals/{deal_id}
    PATCH  /api/o/{org_slug}/deals/{deal_id}                 `changes` or a full form
    DELETE /api/o/{org_slug}/deals/{deal_id}                 to the Papperskorg
    POST   /api/o/{org_slug}/deals/{deal_id}/restore
    POST   /api/o/{org_slug}/deals/{deal_id}/move            {stage_id, after_id?, before_id?,
                                                             lost_reason?, expected_updated_at}
Responses carry `warnings` (e.g. `contact_other_company`). Quotes (Offerter, #119) are
their own records (crm.api.quotes); "Offert skickad" stays a stage (R7).
"""

from datetime import date, datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import Query, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator

from crm.domain.money import MAX_MINOR
from crm.kunder import deals as service
from crm.tenant.context import OrgContextDep
from crm.tenant.endpoints import NO_RECORD_INPUT, org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import Connection, org_tx

router = org_router(tags=["deals"])


def other_org_deal(f: Any) -> dict[str, Any]:
    """Isolation fixture (#20): A's caller names organization B's deal."""
    return {"path": {"deal_id": f.b.deal.id}}


def other_org_deal_patch(f: Any) -> dict[str, Any]:
    return {
        "path": {"deal_id": f.b.deal.id},
        "json": {"changes": [{"field": "description", "expected": None, "value": "x"}]},
    }


def other_org_deal_move(f: Any) -> dict[str, Any]:
    return {
        "path": {"deal_id": f.b.deal.id},
        "json": {
            "stage_id": str(f.b.deal.stage_id),
            "expected_updated_at": "2026-01-01T00:00:00+00:00",
        },
    }


class DealValues(BaseModel):
    # Unknown keys (an `organization_id`, say) are ignored: the organization is the URL's.
    model_config = ConfigDict(extra="ignore")

    name: str | None = Field(default=None, max_length=500)
    pipeline_id: UUID | None = None
    stage_id: UUID | None = None
    company_id: UUID | None = None
    primary_contact_id: UUID | None = None
    amount_minor: int | None = Field(default=None, ge=0, le=MAX_MINOR)
    # Or the amount as typed ("1 990 kr"); the server parses it to öre.
    amount: str | None = Field(default=None, max_length=40)
    currency: str | None = Field(default=None, max_length=3)
    amount_interval: Literal["one_time", "monthly", "yearly"] | None = None
    expected_close_date: date | None = None
    probability: int | None = Field(default=None, ge=0, le=100)
    owner_user_id: UUID | None = None
    lost_reason: str | None = Field(default=None, max_length=2000)
    description: str | None = Field(default=None, max_length=10_000)
    # Sponsorship deals only (#49).
    sponsorship_package_id: UUID | None = None
    season: str | None = Field(default=None, max_length=7)
    # The organization's custom fields (#47): {key or cf_key: value}.
    custom_fields: dict[str, Any] | None = None


class Change(BaseModel):
    field: str = Field(max_length=63)
    expected: Any = None
    value: Any = None


class PatchBody(BaseModel):
    changes: list[Change] | None = Field(default=None, min_length=1, max_length=30)
    values: DealValues | None = None
    expected_updated_at: datetime | None = None

    @model_validator(mode="after")
    def _one_kind(self) -> "PatchBody":
        if (self.changes is None) == (self.values is None):
            raise ValueError("send either changes or values")
        if self.values is not None and self.expected_updated_at is None:
            raise ValueError("a full form needs expected_updated_at")
        return self


class MoveBody(BaseModel):
    stage_id: UUID
    after_id: UUID | None = None
    before_id: UUID | None = None
    lost_reason: str | None = Field(default=None, max_length=2000)
    expected_updated_at: datetime


async def _answer(conn: Connection, ctx: OrgContextDep, row: dict[str, Any]) -> dict[str, Any]:
    [deal] = await service.present(conn, ctx, [row])
    return {"deal": deal, "warnings": await service.warnings_for(conn, ctx, row)}


@org_endpoint(
    router,
    "GET",
    "/pipelines",
    permission="records.read",
    kind="list",
    isolation=NO_RECORD_INPUT,
    reason="lists the caller's own organization's pipelines",
)
async def pipelines(ctx: OrgContextDep) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        return {"pipelines": await service.list_pipelines(conn, ctx)}


@org_endpoint(
    router,
    "GET",
    "/deals",
    permission="records.read",
    kind="list",
    isolation=NO_RECORD_INPUT,
    reason="lists the caller's own organization's deals; the ids only filter",
)
async def list_deals(
    ctx: OrgContextDep,
    q: Annotated[str | None, Query(max_length=200)] = None,
    pipeline_id: UUID | None = None,
    company_id: UUID | None = None,
    contact_id: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        items, total = await service.list_deals(
            conn,
            ctx,
            q=q,
            pipeline_id=pipeline_id,
            company_id=company_id,
            contact_id=contact_id,
            limit=limit,
            offset=offset,
        )
    return {"deals": items, "total": total, "limit": limit, "offset": offset}


@org_endpoint(
    router,
    "POST",
    "/deals",
    permission="records.write",
    kind="write",
    isolation=NO_RECORD_INPUT,
    reason="creates a deal in the caller's own organization; linked ids are checked",
)
async def create_deal(ctx: OrgContextDep, body: DealValues, response: Response) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        row = await service.create_deal(conn, ctx, body.model_dump(exclude_unset=True))
        answer = await _answer(conn, ctx, row)
    response.status_code = 201
    return answer


@org_endpoint(
    router,
    "GET",
    "/deals/{deal_id}",
    permission="records.read",
    kind="read",
    isolation=other_org_deal,
)
async def get_deal(ctx: OrgContextDep, deal_id: UUID) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        # Deleted deals too: their page shows the Papperskorg banner (#39).
        row = await service.get_deal_row(conn, ctx, deal_id)
        return await _answer(conn, ctx, row)


@org_endpoint(
    router,
    "PATCH",
    "/deals/{deal_id}",
    permission="records.write",
    kind="write",
    isolation=other_org_deal_patch,
)
async def update_deal(ctx: OrgContextDep, deal_id: UUID, body: PatchBody) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        if body.changes is not None:
            row = await service.update_deal_fields(
                conn, ctx, deal_id, [(c.field, c.expected, c.value) for c in body.changes]
            )
        else:
            assert body.values is not None and body.expected_updated_at is not None  # noqa: S101
            row = await service.update_deal_form(
                conn,
                ctx,
                deal_id,
                body.values.model_dump(exclude_unset=True),
                body.expected_updated_at,
            )
        return await _answer(conn, ctx, row)


@org_endpoint(
    router,
    "DELETE",
    "/deals/{deal_id}",
    permission="records.delete",
    kind="write",
    isolation=other_org_deal,
)
async def delete_deal(ctx: OrgContextDep, deal_id: UUID) -> Response:
    async with org_tx(ctx) as conn:
        await service.delete_deal(conn, ctx, deal_id)
    return Response(status_code=204)


@org_endpoint(
    router,
    "POST",
    "/deals/{deal_id}/restore",
    permission="records.restore_own",
    kind="write",
    isolation=other_org_deal,
)
async def restore_deal(ctx: OrgContextDep, deal_id: UUID) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        await service.restore_deal(conn, ctx, deal_id)
        row = await service.live_deal(conn, ctx, deal_id)
        return await _answer(conn, ctx, row)


@org_endpoint(
    router,
    "POST",
    "/deals/{deal_id}/move",
    permission="records.write",
    kind="write",
    isolation=other_org_deal_move,
)
async def move_deal(ctx: OrgContextDep, deal_id: UUID, body: MoveBody) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        row = await service.move_deal_to_stage(
            conn,
            ctx,
            deal_id,
            body.stage_id,
            expected_updated_at=body.expected_updated_at,
            after_id=body.after_id,
            before_id=body.before_id,
            lost_reason=body.lost_reason,
        )
        return await _answer(conn, ctx, row)
