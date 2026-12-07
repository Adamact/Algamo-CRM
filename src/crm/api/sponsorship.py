"""Sponsorship packages and deal contributions (#49).

GET    /api/o/{org_slug}/sponsorship-packages                       every member
POST   /api/o/{org_slug}/sponsorship-packages                       org.settings.update
PATCH  /api/o/{org_slug}/sponsorship-packages/{package_id}          org.settings.update
DELETE /api/o/{org_slug}/sponsorship-packages/{package_id}          unused packages only
POST   /api/o/{org_slug}/sponsorship-packages/reorder               {"ids": [...]}
GET    /api/o/{org_slug}/deals/{deal_id}/contributions              every member
POST   /api/o/{org_slug}/deals/{deal_id}/contributions              records.write
PATCH  /api/o/{org_slug}/deals/{deal_id}/contributions/{contribution_id}
DELETE /api/o/{org_slug}/deals/{deal_id}/contributions/{contribution_id}  soft delete
POST   /api/o/{org_slug}/deals/{deal_id}/contributions/{contribution_id}/restore

A deal's package and season are edited through the deal itself (PATCH /deals/{id}).
"""

from typing import Any
from uuid import UUID

from fastapi import Response
from pydantic import BaseModel, Field

from crm.kunder import sponsorship as service
from crm.kunder.sponsorship import ContributionInput, PackageInput
from crm.tenant.context import OrgContextDep
from crm.tenant.endpoints import NO_RECORD_INPUT, org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import org_tx

router = org_router(tags=["kunder"])

OWN = "the caller's own organization's packages; no record ids as input"


def other_org_package(f: Any) -> dict[str, Any]:
    return {"path": {"package_id": f.b.sponsorship.package_id}, "json": {"name": "Kapad"}}


def other_org_package_delete(f: Any) -> dict[str, Any]:
    return {"path": {"package_id": f.b.sponsorship.package_id}}


def other_org_reorder(f: Any) -> dict[str, Any]:
    return {"path": {}, "json": {"ids": [str(f.b.sponsorship.package_id)]}, "expect": "no_effect"}


def other_org_deal(f: Any) -> dict[str, Any]:
    return {
        "path": {"deal_id": f.b.sponsorship.deal_id},
        "json": {"type": "money", "description": "Kapad", "estimated_value_minor": 100},
    }


def other_org_contribution(f: Any) -> dict[str, Any]:
    return {
        "path": {"deal_id": f.b.sponsorship.deal_id, "contribution_id": f.b.sponsorship.id},
        "json": {"description": "Kapad"},
    }


class ReorderBody(BaseModel):
    ids: list[UUID] = Field(max_length=100)


@org_endpoint(
    router, "GET", "/sponsorship-packages", permission="records.read", kind="list",
    isolation=NO_RECORD_INPUT, reason=OWN,
)  # fmt: skip
async def list_packages(ctx: OrgContextDep) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        return {"packages": await service.list_packages(conn, ctx)}


@org_endpoint(
    router, "POST", "/sponsorship-packages", permission="org.settings.update", kind="write",
    isolation=NO_RECORD_INPUT, reason=OWN,
)  # fmt: skip
async def create_package(
    ctx: OrgContextDep, body: PackageInput, response: Response
) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        package = await service.create_package(conn, ctx, body)
    response.status_code = 201
    return {"package": package}


@org_endpoint(
    router, "POST", "/sponsorship-packages/reorder", permission="org.settings.update",
    kind="write", isolation=other_org_reorder,
)  # fmt: skip
async def reorder_packages(ctx: OrgContextDep, body: ReorderBody) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        return {"packages": await service.reorder_packages(conn, ctx, body.ids)}


@org_endpoint(
    router, "PATCH", "/sponsorship-packages/{package_id}", permission="org.settings.update",
    kind="write", isolation=other_org_package,
)  # fmt: skip
async def update_package(
    ctx: OrgContextDep, package_id: UUID, body: PackageInput
) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        return {"package": await service.update_package(conn, ctx, package_id, body)}


@org_endpoint(
    router, "DELETE", "/sponsorship-packages/{package_id}", permission="org.settings.update",
    kind="write", isolation=other_org_package_delete,
)  # fmt: skip
async def delete_package(ctx: OrgContextDep, package_id: UUID) -> Response:
    async with org_tx(ctx) as conn:
        await service.delete_package(conn, ctx, package_id)
    return Response(status_code=204)


@org_endpoint(
    router, "GET", "/deals/{deal_id}/contributions", permission="records.read", kind="read",
    isolation=other_org_deal,
)  # fmt: skip
async def list_contributions(ctx: OrgContextDep, deal_id: UUID) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        await service.sponsorship_deal(conn, ctx, deal_id)
        return {"contributions": await service.list_contributions(conn, ctx, deal_id)}


@org_endpoint(
    router, "POST", "/deals/{deal_id}/contributions", permission="records.write", kind="write",
    isolation=other_org_deal,
)  # fmt: skip
async def create_contribution(
    ctx: OrgContextDep, deal_id: UUID, body: ContributionInput, response: Response
) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        contribution = await service.create_contribution(conn, ctx, deal_id, body)
    response.status_code = 201
    return {"contribution": contribution}


@org_endpoint(
    router, "PATCH", "/deals/{deal_id}/contributions/{contribution_id}",
    permission="records.write", kind="write", isolation=other_org_contribution,
)  # fmt: skip
async def update_contribution(
    ctx: OrgContextDep, deal_id: UUID, contribution_id: UUID, body: ContributionInput
) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        return {
            "contribution": await service.update_contribution(
                conn, ctx, deal_id, contribution_id, body
            )
        }


@org_endpoint(
    router, "DELETE", "/deals/{deal_id}/contributions/{contribution_id}",
    permission="records.write", kind="write", isolation=other_org_contribution,
)  # fmt: skip
async def delete_contribution(ctx: OrgContextDep, deal_id: UUID, contribution_id: UUID) -> Response:
    async with org_tx(ctx) as conn:
        await service.delete_contribution(conn, ctx, deal_id, contribution_id)
    return Response(status_code=204)


@org_endpoint(
    router, "POST", "/deals/{deal_id}/contributions/{contribution_id}/restore",
    permission="records.restore_own", kind="write", isolation=other_org_contribution,
)  # fmt: skip
async def restore_contribution(
    ctx: OrgContextDep, deal_id: UUID, contribution_id: UUID
) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        return {
            "contribution": await service.restore_contribution(conn, ctx, deal_id, contribution_id)
        }
