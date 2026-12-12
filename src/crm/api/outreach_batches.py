"""Utskick (#144): `/api/o/{org_slug}/outreach-batches`.

- `POST /outreach-batches`: the preview, from `ids` (contacts or companies) or a
  `saved_view_id`, with a `template_id` or the member's own `subject` and `body`.
- `GET /outreach-batches[?mine=true]`, `GET /outreach-batches/{id}` (with the items).
- `PATCH /outreach-batches/{id}/items/{item_id}`: an override, or exclude/include.
- `POST .../start`, `POST .../cancel`, `POST .../retry-failed`; `DELETE` (preview only).

Making and starting a batch count against the draft rate limit (`draft_create`). The
drafts are created by the worker job `outreach_batch`; nothing here sends (R1).
"""

import logging
from typing import Annotated, Any
from uuid import UUID

from fastapi import Depends, Query, Response
from pydantic import BaseModel, Field

from crm.auth.deps import get_settings_dep
from crm.core.config import Settings
from crm.outreach import batch as service
from crm.records.filters import Filter
from crm.security.ratelimit import rate_limit
from crm.tenant.context import OrgContext, OrgContextDep, no_support_session
from crm.tenant.endpoints import org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import org_tx
from crm.worker.queue import JobQueue, QueueUnavailable, get_queue

logger = logging.getLogger(__name__)

router = org_router(tags=["outreach"])

SettingsDep = Annotated[Settings, Depends(get_settings_dep)]
QueueDep = Annotated[JobQueue, Depends(get_queue)]
MAX_IDS = 2000


class FilterSnapshot(BaseModel):
    """The record table's search and filters ("Markera alla som matchar", #44)."""

    search: str | None = Field(default=None, max_length=200)
    filters: list[Filter] = Field(default_factory=list, max_length=20)


class RecipientsBody(BaseModel):
    entity_type: str = Field(default="person", max_length=20)
    ids: list[UUID] | None = Field(default=None, max_length=MAX_IDS)
    filter_snapshot: FilterSnapshot | None = None
    saved_view_id: UUID | None = None


class PreviewBody(RecipientsBody):
    template_id: UUID | None = None
    subject: str | None = Field(default=None, max_length=1000)
    body: str | None = Field(default=None, max_length=40000)
    name: str | None = Field(default=None, max_length=1000)


class ItemBody(BaseModel):
    subject_override: str | None = Field(default=None, max_length=1000)
    body_override: str | None = Field(default=None, max_length=40000)
    excluded: bool | None = None


def other_org_people(f: Any) -> dict[str, Any]:
    """A's member names B's contact: 404, no batch is made."""
    return {
        "path": {},
        "json": {"ids": [str(f.b.person.id)], "subject": "Hej {kontakt.fornamn}", "body": "Hej!"},
    }


def other_org_batch(f: Any) -> dict[str, Any]:
    return {"path": {"batch_id": str(f.b.outreach_batch.id)}}


def other_org_item(f: Any) -> dict[str, Any]:
    return {
        "path": {
            "batch_id": str(f.b.outreach_batch.id),
            "item_id": str(f.b.outreach_batch.item_id),
        },
        "json": {"excluded": True},
    }


async def _enqueue(queue: JobQueue, ctx: OrgContext, batch_id: UUID) -> None:
    """After the commit. With the queue down the batch stays queued and the resume job
    starts it within minutes."""
    try:
        await queue.enqueue(
            "outreach_batch",
            org_id=ctx.org.id,
            batch_id=batch_id,
            _job_id=service.job_id(batch_id),
        )
    except QueueUnavailable:
        logger.warning("outreach batch not enqueued", extra={"batch_id": str(batch_id)})


@org_endpoint(
    router,
    "POST",
    "/outreach-batches",
    permission="records.write",
    kind="write",
    isolation=other_org_people,
    status_code=201,
    dependencies=[Depends(no_support_session), Depends(rate_limit("draft_create"))],
)
async def create_batch(
    ctx: OrgContextDep, settings: SettingsDep, body: PreviewBody
) -> dict[str, Any]:
    request = _request(body)
    async with org_tx(ctx) as conn:
        batch_id = await service.create_preview(conn, ctx, settings, request)
        return {"batch": await service.batch_detail(conn, ctx, batch_id)}


def _request(body: RecipientsBody) -> service.PreviewRequest:
    text = body if isinstance(body, PreviewBody) else None
    snapshot = body.filter_snapshot
    return service.PreviewRequest(
        entity_type=body.entity_type,
        ids=tuple(body.ids) if body.ids is not None else None,
        saved_view_id=body.saved_view_id,
        search=snapshot.search if snapshot else None,
        filters=tuple(snapshot.filters) if snapshot else None,
        template_id=text.template_id if text else None,
        subject=text.subject if text else None,
        body=text.body if text else None,
        name=text.name if text else None,
    )


@org_endpoint(
    router,
    "POST",
    "/outreach-batches/recipients",
    permission="records.write",
    kind="read",
    isolation=other_org_people,
    dependencies=[Depends(no_support_session)],
)
async def check_recipients(
    ctx: OrgContextDep, settings: SettingsDep, body: RecipientsBody
) -> dict[str, Any]:
    """The wizard's first step: who gets a draft and who is skipped, and why. Nothing is
    stored."""
    async with org_tx(ctx) as conn:
        found = await service.recipients(conn, ctx, settings, _request(body))
        limit = (await service.outreach_settings(conn, ctx)).batch_max_size
    return {
        "recipients": [service.present_recipient(r) for r in found],
        "max": limit,
    }


@org_endpoint(
    router,
    "GET",
    "/outreach-batches",
    permission="records.read",
    kind="list",
    isolation="no-record-input",
    reason="lists the caller's organization's batches only",
)
async def list_batches(ctx: OrgContextDep, mine: bool = Query(default=False)) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        return {"batches": await service.list_batches(conn, ctx, mine=mine)}


@org_endpoint(
    router,
    "GET",
    "/outreach-batches/{batch_id}",
    permission="records.read",
    kind="read",
    isolation=other_org_batch,
)
async def get_batch(ctx: OrgContextDep, batch_id: UUID) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        return {"batch": await service.batch_detail(conn, ctx, batch_id)}


@org_endpoint(
    router,
    "PATCH",
    "/outreach-batches/{batch_id}/items/{item_id}",
    permission="records.write",
    kind="write",
    isolation=other_org_item,
    dependencies=[Depends(no_support_session)],
)
async def update_item(
    ctx: OrgContextDep, settings: SettingsDep, batch_id: UUID, item_id: UUID, body: ItemBody
) -> dict[str, Any]:
    given = body.model_fields_set
    changes = service.ItemChanges(
        **{
            key: getattr(body, key) for key in ("subject_override", "body_override") if key in given
        },
        excluded=body.excluded,
    )
    async with org_tx(ctx) as conn:
        item = await service.update_item(conn, ctx, settings, batch_id, item_id, changes)
        batch = await service.live_batch(conn, ctx, batch_id)
    return {"item": item, "counts": batch["counts"]}


@org_endpoint(
    router,
    "POST",
    "/outreach-batches/{batch_id}/start",
    permission="records.write",
    kind="write",
    isolation=other_org_batch,
    dependencies=[Depends(no_support_session), Depends(rate_limit("draft_create"))],
)
async def start_batch(
    ctx: OrgContextDep, settings: SettingsDep, queue: QueueDep, batch_id: UUID
) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        await service.start(conn, ctx, settings, batch_id)
    await _enqueue(queue, ctx, batch_id)
    async with org_tx(ctx) as conn:
        return {"batch": await service.batch_detail(conn, ctx, batch_id)}


@org_endpoint(
    router,
    "POST",
    "/outreach-batches/{batch_id}/cancel",
    permission="records.write",
    kind="write",
    isolation=other_org_batch,
    dependencies=[Depends(no_support_session)],
)
async def cancel_batch(ctx: OrgContextDep, batch_id: UUID) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        await service.cancel(conn, ctx, batch_id)
        return {"batch": await service.batch_detail(conn, ctx, batch_id)}


@org_endpoint(
    router,
    "POST",
    "/outreach-batches/{batch_id}/retry-failed",
    permission="records.write",
    kind="write",
    isolation=other_org_batch,
    dependencies=[Depends(no_support_session), Depends(rate_limit("draft_create"))],
)
async def retry_failed(ctx: OrgContextDep, queue: QueueDep, batch_id: UUID) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        await service.retry_failed(conn, ctx, batch_id)
    await _enqueue(queue, ctx, batch_id)
    async with org_tx(ctx) as conn:
        return {"batch": await service.batch_detail(conn, ctx, batch_id)}


@org_endpoint(
    router,
    "DELETE",
    "/outreach-batches/{batch_id}",
    permission="records.write",
    kind="write",
    isolation=other_org_batch,
    status_code=204,
    dependencies=[Depends(no_support_session)],
)
async def delete_batch(ctx: OrgContextDep, batch_id: UUID) -> Response:
    async with org_tx(ctx) as conn:
        await service.delete(conn, ctx, batch_id)
    return Response(status_code=204)
