"""Inställningar → Mål (#99): the organization's goals, shown as widgets on Översikt.

GET    /api/o/{org_slug}/settings/goals?include_archived=     every member
POST   /api/o/{org_slug}/settings/goals                       org.settings.update
PATCH  /api/o/{org_slug}/settings/goals/{goal_id}             {values..., expected_updated_at}
DELETE /api/o/{org_slug}/settings/goals/{goal_id}             "Arkivera" (soft delete)
POST   /api/o/{org_slug}/settings/goals/{goal_id}/restore     "Återställ"

The widgets' numbers: `GET /dashboard/goals` (crm.api.dashboard). Rules and the aggregate:
crm.dashboard.goals.
"""

from typing import Any
from uuid import UUID

from fastapi import Response

from crm.auth.permissions import can
from crm.dashboard import goals as service
from crm.tenant.context import OrgContextDep
from crm.tenant.endpoints import NO_RECORD_INPUT, org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import org_tx

router = org_router(tags=["settings"])


def other_org_goal(f: Any) -> dict[str, Any]:
    """Isolation fixture (#20): A names organization B's goal."""
    return {"path": {"goal_id": f.b.org_goal.id}}


def other_org_goal_patch(f: Any) -> dict[str, Any]:
    return {
        "path": {"goal_id": f.b.org_goal.id},
        "json": {"name": "Ändrat", "expected_updated_at": "2026-01-01T00:00:00+00:00"},
    }


def other_org_goal_restore(f: Any) -> dict[str, Any]:
    return {"path": {"goal_id": f.b.org_goal_archived.id}}


def other_org_pipeline(f: Any) -> dict[str, Any]:
    """A goal in A for organization B's pipeline: refused, nothing created."""
    return {
        "path": {},
        "json": {
            "name": "Mål",
            "pipeline_id": str(f.b.pipeline.id),
            "period_start": "2027-01-01",
            "period_end": "2027-03-31",
            "target_amount_minor": 100000,
        },
        "expect": "no_effect",
    }


@org_endpoint(
    router,
    "GET",
    "/settings/goals",
    permission="records.read",
    kind="list",
    isolation=NO_RECORD_INPUT,
    reason="lists the caller's own organization's goals; no record ids as input",
)
async def list_goals(ctx: OrgContextDep, include_archived: bool = False) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        rows = await service.list_goals(conn, ctx, include_archived=include_archived)
    return {
        "goals": [service.goal_out(row) for row in rows],
        "can_edit": can(ctx, "org.settings.update"),
    }


@org_endpoint(
    router,
    "POST",
    "/settings/goals",
    permission="org.settings.update",
    kind="write",
    isolation=other_org_pipeline,
)
async def create_goal(
    ctx: OrgContextDep, body: service.GoalInput, response: Response
) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        row = await service.create_goal(conn, ctx, body)
    response.status_code = 201
    return {"goal": service.goal_out(row)}


@org_endpoint(
    router,
    "PATCH",
    "/settings/goals/{goal_id}",
    permission="org.settings.update",
    kind="write",
    isolation=other_org_goal_patch,
)
async def update_goal(ctx: OrgContextDep, goal_id: UUID, body: service.GoalPatch) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        row = await service.update_goal(conn, ctx, goal_id, body)
    return {"goal": service.goal_out(row)}


@org_endpoint(
    router,
    "DELETE",
    "/settings/goals/{goal_id}",
    permission="org.settings.update",
    kind="write",
    isolation=other_org_goal,
)
async def archive_goal(ctx: OrgContextDep, goal_id: UUID) -> Response:
    async with org_tx(ctx) as conn:
        await service.archive_goal(conn, ctx, goal_id)
    return Response(status_code=204)


@org_endpoint(
    router,
    "POST",
    "/settings/goals/{goal_id}/restore",
    permission="org.settings.update",
    kind="write",
    isolation=other_org_goal_restore,
)
async def restore_goal(ctx: OrgContextDep, goal_id: UUID) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        row = await service.restore_goal(conn, ctx, goal_id)
    return {"goal": service.goal_out(row)}
