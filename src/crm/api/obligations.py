"""Sponsor return obligations (Motprestationer, #50).

GET    /api/o/{org_slug}/deals/{deal_id}/obligations                  every member
POST   /api/o/{org_slug}/deals/{deal_id}/obligations                  records.write
POST   /api/o/{org_slug}/deals/{deal_id}/obligations/from-package     {"season_start"?}
PATCH  /api/o/{org_slug}/obligations/{obligation_id}                  {"changes": [...]}
DELETE /api/o/{org_slug}/obligations/{obligation_id}                  soft delete
POST   /api/o/{org_slug}/obligations/{obligation_id}/restore

The list across deals is the generic `GET /api/o/{org_slug}/records/sponsor_obligation`
(#38); bulk changes go through the bulk endpoint (#44).
"""

from datetime import date
from typing import Any
from uuid import UUID

from fastapi import Response
from pydantic import BaseModel, ConfigDict, Field

from crm.kunder import obligations as service
from crm.tenant.context import OrgContextDep
from crm.tenant.endpoints import org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import org_tx

router = org_router(tags=["kunder"])


def other_org_deal(f: Any) -> dict[str, Any]:
    return {
        "path": {"deal_id": f.b.obligation.deal_id},
        "json": {"description": "Kapad", "type": "other"},
    }


def other_org_deal_package(f: Any) -> dict[str, Any]:
    return {"path": {"deal_id": f.b.obligation.deal_id}, "json": {}}


def other_org_obligation(f: Any) -> dict[str, Any]:
    return {
        "path": {"obligation_id": f.b.obligation.id},
        "json": {"changes": [{"field": "status", "expected": "planned", "value": "delivered"}]},
    }


class ObligationBody(BaseModel):
    # Unknown keys are refused by the service; the organization is the URL's.
    model_config = ConfigDict(extra="allow")


class FromPackageBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    season_start: date | None = None


class Change(BaseModel):
    field: str = Field(max_length=63)
    expected: Any = None
    value: Any = None


class PatchBody(BaseModel):
    changes: list[Change] = Field(min_length=1, max_length=20)


async def _answer(conn: Any, ctx: Any, row: dict[str, Any]) -> dict[str, Any]:
    [presented] = await service.present(conn, ctx, [row])
    return {"sponsor_obligation": presented}


@org_endpoint(
    router, "GET", "/deals/{deal_id}/obligations", permission="records.read", kind="read",
    isolation=other_org_deal,
)  # fmt: skip
async def list_obligations(ctx: OrgContextDep, deal_id: UUID) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        deal = await service.sponsorship_deal(conn, ctx, deal_id)
        cur = await conn.execute(
            "select season from deals where organization_id = %s and id = %s", (ctx.org.id, deal_id)
        )
        row = await cur.fetchone()
        return {
            "obligations": await service.list_for_deal(conn, ctx, deal_id),
            "default_season_start": service.default_season_start(
                row["season"] if row else None, service.org_today(ctx)
            ).isoformat(),
            "currency": deal["currency"],
        }


@org_endpoint(
    router, "POST", "/deals/{deal_id}/obligations", permission="records.write", kind="write",
    isolation=other_org_deal,
)  # fmt: skip
async def create_obligation(
    ctx: OrgContextDep, deal_id: UUID, body: ObligationBody, response: Response
) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        row = await service.create_obligation(conn, ctx, deal_id, body.model_dump())
        answer = await _answer(conn, ctx, row)
    response.status_code = 201
    return answer


@org_endpoint(
    router, "POST", "/deals/{deal_id}/obligations/from-package", permission="records.write",
    kind="write", isolation=other_org_deal_package,
)  # fmt: skip
async def from_package(ctx: OrgContextDep, deal_id: UUID, body: FromPackageBody) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        start = body.season_start
        if start is None:
            cur = await conn.execute(
                "select season from deals where organization_id = %s and id = %s",
                (ctx.org.id, deal_id),
            )
            row = await cur.fetchone()
            start = service.default_season_start(
                row["season"] if row else None, service.org_today(ctx)
            )
        created = await service.create_from_package(conn, ctx, deal_id, start)
        return {
            "created": await service.present(conn, ctx, created),
            "obligations": await service.list_for_deal(conn, ctx, deal_id),
        }


@org_endpoint(
    router, "PATCH", "/obligations/{obligation_id}", permission="records.write", kind="write",
    isolation=other_org_obligation,
)  # fmt: skip
async def update_obligation(
    ctx: OrgContextDep, obligation_id: UUID, body: PatchBody
) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        row = await service.update_obligation_fields(
            conn, ctx, obligation_id, [(c.field, c.expected, c.value) for c in body.changes]
        )
        return await _answer(conn, ctx, row)


@org_endpoint(
    router, "DELETE", "/obligations/{obligation_id}", permission="records.write", kind="write",
    isolation=other_org_obligation,
)  # fmt: skip
async def delete_obligation(ctx: OrgContextDep, obligation_id: UUID) -> Response:
    async with org_tx(ctx) as conn:
        await service.delete_obligation(conn, ctx, obligation_id)
    return Response(status_code=204)


@org_endpoint(
    router, "POST", "/obligations/{obligation_id}/restore", permission="records.restore_own",
    kind="write", isolation=other_org_obligation,
)  # fmt: skip
async def restore_obligation(ctx: OrgContextDep, obligation_id: UUID) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        row = await service.restore_obligation(conn, ctx, obligation_id)
        return await _answer(conn, ctx, row)
