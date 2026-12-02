"""Tasks (Uppgifter, #41).

GET    /api/o/{org_slug}/tasks?company_id=|person_id=|deal_id=&assignee=me|all|inactive
                              &status=open|done&done_days=30
POST   /api/o/{org_slug}/tasks                        {title, …, links: [{entity_type, id}]}
GET    /api/o/{org_slug}/tasks/{task_id}
PATCH  /api/o/{org_slug}/tasks/{task_id}              {changes: [{field, expected, value}]}
DELETE /api/o/{org_slug}/tasks/{task_id}              to the Papperskorg
POST   /api/o/{org_slug}/tasks/{task_id}/restore
POST   /api/o/{org_slug}/tasks/{task_id}/complete
POST   /api/o/{org_slug}/tasks/{task_id}/reopen
POST   /api/o/{org_slug}/tasks/{task_id}/links        {entity_type, id}
DELETE /api/o/{org_slug}/tasks/{task_id}/links/{link_id}
"""

from datetime import date
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import Query, Response
from pydantic import BaseModel, ConfigDict, Field

from crm.auth.permissions import can
from crm.core.errors import ApiError
from crm.kunder import tasks as service
from crm.tenant.context import OrgContextDep
from crm.tenant.endpoints import NO_RECORD_INPUT, org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import org_tx

router = org_router(tags=["tasks"])

EntityType = Literal["company", "person", "deal"]


def other_org_task(f: Any) -> dict[str, Any]:
    """Isolation fixture (#20): A's caller names organization B's task."""
    return {"path": {"task_id": f.b.task.id}}


def other_org_task_patch(f: Any) -> dict[str, Any]:
    return {
        "path": {"task_id": f.b.task.id},
        "json": {"changes": [{"field": "title", "expected": "Möte", "value": "x"}]},
    }


def other_org_task_link(f: Any) -> dict[str, Any]:
    return {
        "path": {"task_id": f.b.task.id},
        "json": {"entity_type": "company", "id": str(f.b.task.company_id)},
    }


def other_org_task_link_path(f: Any) -> dict[str, Any]:
    return {"path": {"task_id": f.b.task.id, "link_id": f.b.task.link_id}}


class LinkIn(BaseModel):
    entity_type: EntityType
    id: UUID


class CreateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(max_length=300)
    description: str | None = Field(default=None, max_length=10_000)
    due_date: date | None = None
    status: Literal["todo", "in_progress", "done"] | None = None
    assignee_user_id: UUID | None = None
    links: list[LinkIn] = Field(min_length=1, max_length=20)


class Change(BaseModel):
    model_config = ConfigDict(extra="forbid")

    field: Literal["title", "description", "due_date", "status", "assignee_user_id"]
    expected: Any = None
    value: Any = None


class PatchBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    changes: list[Change] = Field(min_length=1, max_length=10)


async def _one(ctx: OrgContextDep, conn: Any, task_id: UUID) -> dict[str, Any]:
    row = await service.live_task(conn, ctx, task_id)
    [task] = await service.present(conn, ctx, [row])
    return task


@org_endpoint(
    router,
    "GET",
    "/tasks",
    permission="records.read",
    kind="list",
    isolation=NO_RECORD_INPUT,
    reason="lists tasks of the caller's own organization; ids only filter",
)
async def list_tasks(
    ctx: OrgContextDep,
    company_id: UUID | None = None,
    person_id: UUID | None = None,
    deal_id: UUID | None = None,
    assignee: Literal["me", "all", "inactive"] = "all",
    status: Literal["open", "done"] | None = None,
    done_days: Annotated[int | None, Query(ge=1, le=366)] = None,
) -> dict[str, Any]:
    targets = [
        (e, i) for e, i in (("company", company_id), ("person", person_id), ("deal", deal_id)) if i
    ]
    if len(targets) > 1:
        raise ApiError(422, "invalid_field", details={"field": "target", "reason": "one"})
    if assignee == "inactive" and not can(ctx, "members.manage"):
        raise ApiError(403, "forbidden")
    async with org_tx(ctx) as conn:
        tasks = await service.list_tasks(
            conn,
            ctx,
            target=targets[0] if targets else None,
            assignee=assignee,
            status=status,
            done_days=done_days,
        )
    return {"tasks": tasks}


@org_endpoint(
    router,
    "POST",
    "/tasks",
    permission="records.write",
    kind="write",
    isolation=NO_RECORD_INPUT,
    reason="creates a task in the caller's own organization; every linked id is checked",
)
async def create_task(ctx: OrgContextDep, body: CreateBody, response: Response) -> dict[str, Any]:
    values = body.model_dump(exclude_unset=True, exclude={"links"})
    async with org_tx(ctx) as conn:
        row = await service.create_task(
            conn, ctx, values, [(link.entity_type, link.id) for link in body.links]
        )
        [task] = await service.present(conn, ctx, [row])
    response.status_code = 201
    return {"task": task}


@org_endpoint(
    router, "GET", "/tasks/{task_id}", permission="records.read", kind="read",
    isolation=other_org_task,
)  # fmt: skip
async def get_task(ctx: OrgContextDep, task_id: UUID) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        return {"task": await _one(ctx, conn, task_id)}


@org_endpoint(
    router, "PATCH", "/tasks/{task_id}", permission="records.write", kind="write",
    isolation=other_org_task_patch,
)  # fmt: skip
async def update_task(ctx: OrgContextDep, task_id: UUID, body: PatchBody) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        await service.update_task(
            conn, ctx, task_id, [(c.field, c.expected, c.value) for c in body.changes]
        )
        return {"task": await _one(ctx, conn, task_id)}


@org_endpoint(
    router, "DELETE", "/tasks/{task_id}", permission="records.delete", kind="write",
    isolation=other_org_task,
)  # fmt: skip
async def delete_task(ctx: OrgContextDep, task_id: UUID) -> Response:
    async with org_tx(ctx) as conn:
        await service.delete_task(conn, ctx, task_id)
    return Response(status_code=204)


@org_endpoint(
    router, "POST", "/tasks/{task_id}/restore", permission="records.restore_own", kind="write",
    isolation=other_org_task,
)  # fmt: skip
async def restore_task(ctx: OrgContextDep, task_id: UUID) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        await service.restore_task(conn, ctx, task_id)
        return {"task": await _one(ctx, conn, task_id)}


@org_endpoint(
    router, "POST", "/tasks/{task_id}/complete", permission="records.write", kind="write",
    isolation=other_org_task,
)  # fmt: skip
async def complete_task(ctx: OrgContextDep, task_id: UUID) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        await service.set_done(conn, ctx, task_id, True)
        return {"task": await _one(ctx, conn, task_id)}


@org_endpoint(
    router, "POST", "/tasks/{task_id}/reopen", permission="records.write", kind="write",
    isolation=other_org_task,
)  # fmt: skip
async def reopen_task(ctx: OrgContextDep, task_id: UUID) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        await service.set_done(conn, ctx, task_id, False)
        return {"task": await _one(ctx, conn, task_id)}


@org_endpoint(
    router, "POST", "/tasks/{task_id}/links", permission="records.write", kind="write",
    isolation=other_org_task_link,
)  # fmt: skip
async def add_link(ctx: OrgContextDep, task_id: UUID, body: LinkIn) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        await service.live_task(conn, ctx, task_id)
        await service.set_link(conn, ctx, task_id, body.entity_type, body.id)
        return {"task": await _one(ctx, conn, task_id)}


@org_endpoint(
    router, "DELETE", "/tasks/{task_id}/links/{link_id}", permission="records.write",
    kind="write", isolation=other_org_task_link_path,
)  # fmt: skip
async def remove_link(ctx: OrgContextDep, task_id: UUID, link_id: UUID) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        await service.remove_link(conn, ctx, task_id, link_id)
        return {"task": await _one(ctx, conn, task_id)}
