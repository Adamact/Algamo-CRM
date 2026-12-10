"""Offerter and offert tiers (#119).

GET    /api/o/{org_slug}/quotes                       filters, sort, cursor pagination
POST   /api/o/{org_slug}/quotes                       {deal_id, ...}
GET    /api/o/{org_slug}/quotes/{quote_id}            also from the Papperskorg
PATCH  /api/o/{org_slug}/quotes/{quote_id}            {values, expected_updated_at}
DELETE /api/o/{org_slug}/quotes/{quote_id}            to the Papperskorg
POST   /api/o/{org_slug}/quotes/{quote_id}/restore
GET    /api/o/{org_slug}/deals/{deal_id}/quotes
GET    /api/o/{org_slug}/companies/{company_id}/quotes
GET    /api/o/{org_slug}/quote-tiers                  every member (the quote form picks one)
POST   /api/o/{org_slug}/quote-tiers                  org.settings.update (admins)
PATCH  /api/o/{org_slug}/quote-tiers/{tier_id}        org.settings.update
DELETE /api/o/{org_slug}/quote-tiers/{tier_id}        unused tiers only (409 tier_in_use)
POST   /api/o/{org_slug}/quote-tiers/reorder          {"ids": [...]}

A quote's status is not changed here (#121). Settings: the `quotes` section of
/settings/sections (`default_validity_days`, `sent_stage_id`).
"""

from datetime import date, datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import Query, Response
from pydantic import BaseModel, ConfigDict, Field

from crm.kunder import quote_tiers as tiers
from crm.kunder import quotes as service
from crm.kunder.quote_tiers import TierInput
from crm.tenant.context import OrgContextDep
from crm.tenant.endpoints import NO_RECORD_INPUT, org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import Connection, org_tx

router = org_router(tags=["quotes"])

OWN = "the caller's own organization's records; ids in the body or query only filter"
OWN_TIERS = "the caller's own organization's tiers; no record ids as input"


def other_org_quote(f: Any) -> dict[str, Any]:
    """Isolation fixture (#20): A's caller names organization B's quote."""
    return {"path": {"quote_id": f.b.quote.id}}


def other_org_quote_patch(f: Any) -> dict[str, Any]:
    return {
        "path": {"quote_id": f.b.quote.id},
        "json": {"values": {"title": "Kapad"}, "expected_updated_at": "2026-01-01T00:00:00Z"},
    }


def other_org_deal(f: Any) -> dict[str, Any]:
    return {"path": {"deal_id": f.b.quote.deal_id}}


def other_org_company(f: Any) -> dict[str, Any]:
    return {"path": {"company_id": f.b.quote.company_id}}


def other_org_tier(f: Any) -> dict[str, Any]:
    return {"path": {"tier_id": f.b.quote.tier_id}, "json": {"name": "Kapad"}}


def other_org_tier_delete(f: Any) -> dict[str, Any]:
    return {"path": {"tier_id": f.b.quote.tier_id}}


def other_org_tier_reorder(f: Any) -> dict[str, Any]:
    return {"path": {}, "json": {"ids": [str(f.b.quote.tier_id)]}, "expect": "no_effect"}


class QuoteValues(BaseModel):
    # Unknown keys are refused by the service (`invalid_field`/`unknown`), read-only ones
    # such as `status` with `read_only`.
    model_config = ConfigDict(extra="allow")

    title: str | None = Field(default=None, max_length=1000)
    value_description: str | None = Field(default=None, max_length=10_000)
    notes: str | None = Field(default=None, max_length=50_000)
    amount: str | None = Field(default=None, max_length=40)


class CreateBody(QuoteValues):
    deal_id: UUID


class PatchBody(BaseModel):
    values: QuoteValues
    expected_updated_at: datetime


class ReorderBody(BaseModel):
    ids: list[UUID] = Field(max_length=100)


async def _one(conn: Connection, ctx: OrgContextDep, row: dict[str, Any]) -> dict[str, Any]:
    [quote] = await service.present(conn, ctx, [row])
    return {"quote": quote}


Sort = Literal[
    "quote_number",
    "title",
    "status",
    "amount_minor",
    "currency",
    "billing_period",
    "invoice_volume_per_month",
    "binding_months",
    "valid_until",
    "sent_at",
    "decided_at",
    "created_at",
    "updated_at",
]
Status = Literal["draft", "sent", "accepted", "rejected", "expired", "withdrawn"]


@org_endpoint(
    router, "GET", "/quotes", permission="records.read", kind="list",
    isolation=NO_RECORD_INPUT, reason=OWN,
)  # fmt: skip
async def list_quotes(
    ctx: OrgContextDep,
    status: Annotated[list[Status] | None, Query(max_length=6)] = None,
    tier_id: UUID | None = None,
    owner_user_id: UUID | None = None,
    owner_missing: bool = False,
    valid_until_from: date | None = None,
    valid_until_to: date | None = None,
    valid_within_days: Annotated[int | None, Query(ge=0, le=3650)] = None,
    sort: Sort = "created_at",
    order: Literal["asc", "desc"] = "desc",
    cursor: Annotated[str | None, Query(max_length=1000)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        items, next_cursor = await service.list_quotes(
            conn,
            ctx,
            statuses=status or (),
            tier_id=tier_id,
            owner_user_id=owner_user_id,
            owner_missing=owner_missing,
            valid_until_from=valid_until_from,
            valid_until_to=valid_until_to,
            valid_within_days=valid_within_days,
            sort=sort,
            descending=order == "desc",
            cursor=cursor,
            limit=limit,
        )
    return {"quotes": items, "next_cursor": next_cursor}


@org_endpoint(
    router, "POST", "/quotes", permission="records.write", kind="write",
    isolation=NO_RECORD_INPUT,
    reason="creates a quote in the caller's own organization; the deal and linked ids are"
    " checked to be the organization's own",
)  # fmt: skip
async def create_quote(ctx: OrgContextDep, body: CreateBody, response: Response) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        row = await service.create_quote(conn, ctx, body.model_dump(exclude_unset=True))
        answer = await _one(conn, ctx, row)
    response.status_code = 201
    return answer


@org_endpoint(
    router, "GET", "/quotes/{quote_id}", permission="records.read", kind="read",
    isolation=other_org_quote,
)  # fmt: skip
async def get_quote(ctx: OrgContextDep, quote_id: UUID) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        return await _one(conn, ctx, await service.get_quote_row(conn, ctx, quote_id))


@org_endpoint(
    router, "PATCH", "/quotes/{quote_id}", permission="records.write", kind="write",
    isolation=other_org_quote_patch,
)  # fmt: skip
async def update_quote(ctx: OrgContextDep, quote_id: UUID, body: PatchBody) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        row = await service.update_quote(
            conn,
            ctx,
            quote_id,
            body.values.model_dump(exclude_unset=True),
            body.expected_updated_at,
        )
        return await _one(conn, ctx, row)


@org_endpoint(
    router, "DELETE", "/quotes/{quote_id}", permission="records.delete", kind="write",
    isolation=other_org_quote,
)  # fmt: skip
async def delete_quote(ctx: OrgContextDep, quote_id: UUID) -> Response:
    async with org_tx(ctx) as conn:
        await service.delete_quote(conn, ctx, quote_id)
    return Response(status_code=204)


@org_endpoint(
    router, "POST", "/quotes/{quote_id}/restore", permission="records.restore_own",
    kind="write", isolation=other_org_quote,
)  # fmt: skip
async def restore_quote(ctx: OrgContextDep, quote_id: UUID) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        await service.restore_quote(conn, ctx, quote_id)
        return await _one(conn, ctx, await service.live_quote(conn, ctx, quote_id))


@org_endpoint(
    router, "GET", "/deals/{deal_id}/quotes", permission="records.read", kind="read",
    isolation=other_org_deal,
)  # fmt: skip
async def deal_quotes(ctx: OrgContextDep, deal_id: UUID) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        await service.ensure_live_parent(conn, ctx, "deals", deal_id)
        items, _ = await service.list_quotes(conn, ctx, deal_id=deal_id, limit=200)
    return {"quotes": items}


@org_endpoint(
    router, "GET", "/companies/{company_id}/quotes", permission="records.read", kind="read",
    isolation=other_org_company,
)  # fmt: skip
async def company_quotes(ctx: OrgContextDep, company_id: UUID) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        await service.ensure_live_parent(conn, ctx, "companies", company_id)
        items, _ = await service.list_quotes(conn, ctx, company_id=company_id, limit=200)
    return {"quotes": items}


# --- tiers ---------------------------------------------------------------------------------


@org_endpoint(
    router, "GET", "/quote-tiers", permission="records.read", kind="list",
    isolation=NO_RECORD_INPUT, reason=OWN_TIERS,
)  # fmt: skip
async def list_tiers(ctx: OrgContextDep) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        return {"tiers": await tiers.list_tiers(conn, ctx)}


@org_endpoint(
    router, "POST", "/quote-tiers", permission="org.settings.update", kind="write",
    isolation=NO_RECORD_INPUT, reason=OWN_TIERS,
)  # fmt: skip
async def create_tier(ctx: OrgContextDep, body: TierInput, response: Response) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        tier = await tiers.create_tier(conn, ctx, body)
    response.status_code = 201
    return {"tier": tier}


@org_endpoint(
    router, "POST", "/quote-tiers/reorder", permission="org.settings.update", kind="write",
    isolation=other_org_tier_reorder,
)  # fmt: skip
async def reorder_tiers(ctx: OrgContextDep, body: ReorderBody) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        return {"tiers": await tiers.reorder_tiers(conn, ctx, body.ids)}


@org_endpoint(
    router, "PATCH", "/quote-tiers/{tier_id}", permission="org.settings.update", kind="write",
    isolation=other_org_tier,
)  # fmt: skip
async def update_tier(ctx: OrgContextDep, tier_id: UUID, body: TierInput) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        return {"tier": await tiers.update_tier(conn, ctx, tier_id, body)}


@org_endpoint(
    router, "DELETE", "/quote-tiers/{tier_id}", permission="org.settings.update", kind="write",
    isolation=other_org_tier_delete,
)  # fmt: skip
async def delete_tier(ctx: OrgContextDep, tier_id: UUID) -> Response:
    async with org_tx(ctx) as conn:
        await tiers.delete_tier(conn, ctx, tier_id)
    return Response(status_code=204)
