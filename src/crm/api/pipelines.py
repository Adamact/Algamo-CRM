"""Pipeline settings (Inställningar → Pipelines, #46). Reads stay in `deals.py`
(`GET /pipelines`); every route here needs `org.settings.update`.

    GET    /api/o/{org_slug}/pipelines/deal-counts                      live deals per stage
    POST   /api/o/{org_slug}/pipelines                                  {name, kind, template}
    PATCH  /api/o/{org_slug}/pipelines/{pipeline_id}                    {name?, is_default?,
                                                                         expected_updated_at?}
    DELETE /api/o/{org_slug}/pipelines/{pipeline_id}?move_to_stage_id=
    POST   /api/o/{org_slug}/pipelines/{pipeline_id}/stages             {name, category, ...}
    PATCH  /api/o/{org_slug}/pipelines/{pipeline_id}/stages/{stage_id}
    DELETE /api/o/{org_slug}/pipelines/{pipeline_id}/stages/{stage_id}?move_to_stage_id=
    POST   /api/o/{org_slug}/pipelines/{pipeline_id}/stages/reorder     {stage_ids}

Errors: `pipeline_stage_categories`, `immutable_field`, `last_pipeline`,
`move_target_required` (with `deals`), `stale_write`.
"""

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from fastapi import Response
from pydantic import BaseModel, ConfigDict, Field

from crm.kunder import pipelines_admin as service
from crm.tenant.context import OrgContextDep
from crm.tenant.endpoints import NO_RECORD_INPUT, org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import org_tx

router = org_router(tags=["pipelines"])

COLOR = r"^[a-z]+$"


def other_org_pipeline(f: Any) -> dict[str, Any]:
    """Isolation fixture (#20): A's caller names organization B's pipeline."""
    return {
        "path": {"pipeline_id": f.b.pipeline.id},
        "json": {"name": "Läckt", "expected_updated_at": None},
    }


def other_org_pipeline_delete(f: Any) -> dict[str, Any]:
    return {"path": {"pipeline_id": f.b.pipeline.id}}


def other_org_stage(f: Any) -> dict[str, Any]:
    return {
        "path": {"pipeline_id": f.b.pipeline.id, "stage_id": f.b.pipeline.open_id},
        "json": {"name": "Läckt"},
    }


def other_org_stage_delete(f: Any) -> dict[str, Any]:
    return {"path": {"pipeline_id": f.b.pipeline.id, "stage_id": f.b.pipeline.open_id}}


def other_org_new_stage(f: Any) -> dict[str, Any]:
    return {"path": {"pipeline_id": f.b.pipeline.id}, "json": {"name": "Läckt"}}


def other_org_reorder(f: Any) -> dict[str, Any]:
    return {
        "path": {"pipeline_id": f.b.pipeline.id},
        "json": {"stage_ids": [str(s) for s in f.b.pipeline.stage_ids]},
    }


class _Body(BaseModel):
    # Unknown keys (an `organization_id`, say) are ignored: the organization is the URL's.
    model_config = ConfigDict(extra="ignore")


class NewPipeline(_Body):
    name: str = Field(max_length=500)
    kind: Literal["sales", "sponsorship"]
    template: Literal["sales_b2b", "sponsorship", "empty", "blank"]


class PipelinePatch(_Body):
    name: str | None = Field(default=None, max_length=500)
    is_default: bool | None = None
    # Accepted only to be refused with `immutable_field`.
    kind: str | None = Field(default=None, max_length=40)
    expected_updated_at: datetime | None = None


class NewStage(_Body):
    name: str = Field(max_length=500)
    category: Literal["open", "won", "lost"] = "open"
    probability: int | None = Field(default=None, ge=0, le=100)
    color: str | None = Field(default=None, pattern=COLOR, max_length=20)


class StagePatch(_Body):
    name: str | None = Field(default=None, max_length=500)
    category: Literal["open", "won", "lost"] | None = None
    probability: int | None = Field(default=None, ge=0, le=100)
    color: str | None = Field(default=None, pattern=COLOR, max_length=20)
    # Accepted only to be refused with `immutable_field`.
    key: str | None = Field(default=None, max_length=63)
    expected_updated_at: datetime | None = None


class Reorder(_Body):
    stage_ids: list[UUID] = Field(min_length=1, max_length=100)


def _pipeline(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "name": row["name"],
        "kind": row["kind"],
        "is_default": row["is_default"],
        "currency": row["currency"],
        "position": row["position"],
        "updated_at": row["updated_at"].isoformat(),
        "system_key": row["system_key"],
    }


def _stage(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "pipeline_id": str(row["pipeline_id"]),
        "key": row["key"],
        "name": row["name"],
        "category": row["category"],
        "probability": row["probability"],
        "color": row["color"],
        "position": row["position"],
        "updated_at": row["updated_at"].isoformat(),
        "system_key": row["system_key"],
    }


def _changes(body: BaseModel, *fields: str) -> dict[str, Any]:
    """The fields the client sent; explicit nulls included (clearing a color)."""
    sent = body.model_fields_set
    return {name: getattr(body, name) for name in fields if name in sent}


@org_endpoint(
    router,
    "GET",
    "/pipelines/deal-counts",
    permission="records.read",
    kind="list",
    isolation=NO_RECORD_INPUT,
    reason="counts the caller's own organization's deals per stage",
)
async def deal_counts(ctx: OrgContextDep) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        return {"counts": await service.deal_counts(conn, ctx)}


@org_endpoint(
    router,
    "POST",
    "/pipelines",
    permission="org.settings.update",
    kind="write",
    isolation=NO_RECORD_INPUT,
    reason="creates a pipeline in the caller's own organization from a template",
)
async def create_pipeline(
    ctx: OrgContextDep, body: NewPipeline, response: Response
) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        row = await service.create_pipeline(
            conn, ctx, name=body.name, kind=body.kind, template=body.template
        )
    response.status_code = 201
    return {"pipeline": _pipeline(row)}


@org_endpoint(
    router,
    "PATCH",
    "/pipelines/{pipeline_id}",
    permission="org.settings.update",
    kind="write",
    isolation=other_org_pipeline,
)
async def update_pipeline(
    ctx: OrgContextDep, pipeline_id: UUID, body: PipelinePatch
) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        row = await service.update_pipeline(
            conn,
            ctx,
            pipeline_id,
            _changes(body, "name", "is_default", "kind"),
            body.expected_updated_at,
        )
    return {"pipeline": _pipeline(row)}


@org_endpoint(
    router,
    "DELETE",
    "/pipelines/{pipeline_id}",
    permission="org.settings.update",
    kind="write",
    isolation=other_org_pipeline_delete,
)
async def delete_pipeline(
    ctx: OrgContextDep, pipeline_id: UUID, move_to_stage_id: UUID | None = None
) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        moved = await service.delete_pipeline(conn, ctx, pipeline_id, move_to_stage_id)
    return {"moved": moved}


@org_endpoint(
    router,
    "POST",
    "/pipelines/{pipeline_id}/stages",
    permission="org.settings.update",
    kind="write",
    isolation=other_org_new_stage,
)
async def create_stage(
    ctx: OrgContextDep, pipeline_id: UUID, body: NewStage, response: Response
) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        row = await service.create_stage(conn, ctx, pipeline_id, body.model_dump())
    response.status_code = 201
    return {"stage": _stage(row)}


@org_endpoint(
    router,
    "POST",
    "/pipelines/{pipeline_id}/stages/reorder",
    permission="org.settings.update",
    kind="write",
    isolation=other_org_reorder,
)
async def reorder_stages(ctx: OrgContextDep, pipeline_id: UUID, body: Reorder) -> Response:
    async with org_tx(ctx) as conn:
        await service.reorder_stages(conn, ctx, pipeline_id, body.stage_ids)
    return Response(status_code=204)


@org_endpoint(
    router,
    "PATCH",
    "/pipelines/{pipeline_id}/stages/{stage_id}",
    permission="org.settings.update",
    kind="write",
    isolation=other_org_stage,
)
async def update_stage(
    ctx: OrgContextDep, pipeline_id: UUID, stage_id: UUID, body: StagePatch
) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        row = await service.update_stage(
            conn,
            ctx,
            pipeline_id,
            stage_id,
            _changes(body, "name", "category", "probability", "color", "key"),
            body.expected_updated_at,
        )
    return {"stage": _stage(row)}


@org_endpoint(
    router,
    "DELETE",
    "/pipelines/{pipeline_id}/stages/{stage_id}",
    permission="org.settings.update",
    kind="write",
    isolation=other_org_stage_delete,
)
async def delete_stage(
    ctx: OrgContextDep, pipeline_id: UUID, stage_id: UUID, move_to_stage_id: UUID | None = None
) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        moved = await service.delete_stage(conn, ctx, pipeline_id, stage_id, move_to_stage_id)
    return {"moved": moved}
