"""Favorites (#43): the caller's own stars, for the Favoriter sidebar section.

    GET    /api/o/{org_slug}/favorites
    POST   /api/o/{org_slug}/favorites                     {target_type, target_id}
    DELETE /api/o/{org_slug}/favorites/{favorite_id}
    POST   /api/o/{org_slug}/favorites/{favorite_id}/move  {before_id?, after_id?}

Everyone, Läsare included, can use favorites.
"""

from typing import Any, Literal
from uuid import UUID

from fastapi import Response
from pydantic import BaseModel, ConfigDict

from crm.kunder import favorites as service
from crm.tenant.context import OrgContextDep
from crm.tenant.endpoints import NO_RECORD_INPUT, org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import org_tx

router = org_router(tags=["favorites"])


def other_org_favorite(f: Any) -> dict[str, Any]:
    """Isolation fixture (#20): A's caller names organization B's favorite."""
    return {"path": {"favorite_id": f.b.favorite.id}}


def other_org_favorite_move(f: Any) -> dict[str, Any]:
    return {"path": {"favorite_id": f.b.favorite.id}, "json": {}}


def other_org_target(f: Any) -> dict[str, Any]:
    return {
        "path": {},
        "json": {"target_type": "company", "target_id": str(f.b.favorite.target_id)},
    }


class AddBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_type: Literal["company", "person", "deal", "saved_view"]
    target_id: UUID


class MoveBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    before_id: UUID | None = None
    after_id: UUID | None = None


async def _listed(ctx: OrgContextDep) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        return {"favorites": await service.list_favorites(conn, ctx)}


@org_endpoint(
    router,
    "GET",
    "/favorites",
    permission="records.read",
    kind="list",
    isolation=NO_RECORD_INPUT,
    reason="lists the caller's own favorites in the caller's own organization",
)
async def list_favorites(ctx: OrgContextDep) -> dict[str, Any]:
    return await _listed(ctx)


@org_endpoint(
    router, "POST", "/favorites", permission="records.read", kind="write",
    isolation=other_org_target,
)  # fmt: skip
async def add_favorite(ctx: OrgContextDep, body: AddBody, response: Response) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        favorite_id = await service.add_favorite(conn, ctx, body.target_type, body.target_id)
        listed = await service.list_favorites(conn, ctx)
    response.status_code = 201
    return {"id": str(favorite_id), "favorites": listed}


@org_endpoint(
    router, "DELETE", "/favorites/{favorite_id}", permission="records.read", kind="write",
    isolation=other_org_favorite,
)  # fmt: skip
async def remove_favorite(ctx: OrgContextDep, favorite_id: UUID) -> Response:
    async with org_tx(ctx) as conn:
        await service.remove_favorite(conn, ctx, favorite_id)
    return Response(status_code=204)


@org_endpoint(
    router, "POST", "/favorites/{favorite_id}/move", permission="records.read", kind="write",
    isolation=other_org_favorite_move,
)  # fmt: skip
async def move_favorite(ctx: OrgContextDep, favorite_id: UUID, body: MoveBody) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        await service.move_favorite(
            conn, ctx, favorite_id, before_id=body.before_id, after_id=body.after_id
        )
        return {"favorites": await service.list_favorites(conn, ctx)}
