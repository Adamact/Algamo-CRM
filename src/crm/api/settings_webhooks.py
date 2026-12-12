"""Inställningar → Webhooks (#137): admins only (org.settings.update).

    GET    /api/o/{org_slug}/settings/webhooks                          endpoints + event types
    POST   /api/o/{org_slug}/settings/webhooks                          {endpoint, secret}
    PATCH  /api/o/{org_slug}/settings/webhooks/{endpoint_id}
    DELETE /api/o/{org_slug}/settings/webhooks/{endpoint_id}
    POST   /api/o/{org_slug}/settings/webhooks/{endpoint_id}/test       "Skicka testhändelse"
    GET    /api/o/{org_slug}/settings/webhooks/{endpoint_id}/deliveries (last 50)
    POST   /api/o/{org_slug}/settings/webhooks/deliveries/{delivery_id}/retry

The secret is in the answer of a create only. A create needs `gdpr_confirmed: true` (the
admin's confirmation that data leaves the CRM). Every change is in the field history and
audited (`webhook.*`). URLs are checked against SSRF when saved (crm.webhooks.ssrf).
"""

import logging
import time
from typing import Annotated, Any
from uuid import UUID

from fastapi import Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from crm.auth.deps import get_settings_dep
from crm.auth.permissions import can, forbidden
from crm.core.config import Settings
from crm.core.errors import ApiError
from crm.security.keyring import keyring_or_unavailable
from crm.tenant.context import OrgContextDep
from crm.tenant.endpoints import NO_RECORD_INPUT, org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import org_tx
from crm.webhooks import endpoints, outbox, ssrf
from crm.worker.queue import JobQueue, get_queue

logger = logging.getLogger(__name__)
router = org_router(tags=["webhooks"])

SettingsDep = Annotated[Settings, Depends(get_settings_dep)]
QueueDep = Annotated[JobQueue, Depends(get_queue)]
DISPATCH_JOB = "dispatch_webhooks_for_org"


def get_resolver(request: Request) -> ssrf.Resolver:
    """The DNS resolver for URL checks; tests put a fake on `app.state.webhook_resolver`."""
    resolver: ssrf.Resolver = getattr(request.app.state, "webhook_resolver", ssrf.system_resolver)
    return resolver


ResolverDep = Annotated[ssrf.Resolver, Depends(get_resolver)]


class CreateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(max_length=200)
    url: str = Field(max_length=ssrf.MAX_URL_CHARS)
    event_types: list[str] = Field(max_length=50)
    gdpr_confirmed: bool = False


class UpdateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, max_length=200)
    url: str | None = Field(default=None, max_length=ssrf.MAX_URL_CHARS)
    event_types: list[str] | None = Field(default=None, max_length=50)
    is_active: bool | None = None


def other_org_webhook(f: Any) -> dict[str, Any]:
    """Isolation fixture (#20): A's admin names organization B's endpoint."""
    return {"path": {"endpoint_id": f.b.webhook_endpoint.id}, "json": {"name": "Ändrad"}}


def other_org_webhook_read(f: Any) -> dict[str, Any]:
    return {"path": {"endpoint_id": f.b.webhook_endpoint.id}}


def other_org_delivery(f: Any) -> dict[str, Any]:
    return {"path": {"delivery_id": f.b.webhook_endpoint.delivery_id}}


@org_endpoint(
    router,
    "GET",
    "/settings/webhooks",
    permission="org.settings.update",
    kind="read",
    isolation=NO_RECORD_INPUT,
    reason="lists the caller's own organization's webhooks",
)
async def list_webhooks(ctx: OrgContextDep) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        rows = await endpoints.list_endpoints(conn, ctx)
    return {
        "endpoints": [endpoints.present(row) for row in rows],
        "event_types": list(outbox.EVENT_TYPES),
    }


@org_endpoint(
    router,
    "POST",
    "/settings/webhooks",
    permission="org.settings.update",
    kind="write",
    isolation=NO_RECORD_INPUT,
    reason="creates a webhook in the caller's own organization; it names no record",
    status_code=201,
)
async def create_webhook(
    ctx: OrgContextDep, settings: SettingsDep, resolve: ResolverDep, body: CreateBody
) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        row, secret = await endpoints.create_endpoint(
            conn,
            ctx,
            keyring_or_unavailable(settings, "webhook secrets"),
            body.model_dump(),
            resolve,
        )
    return {"endpoint": endpoints.present(row), "secret": secret}


@org_endpoint(
    router,
    "PATCH",
    "/settings/webhooks/{endpoint_id}",
    permission="org.settings.update",
    kind="write",
    isolation=other_org_webhook,
)
async def update_webhook(
    ctx: OrgContextDep, resolve: ResolverDep, endpoint_id: UUID, body: UpdateBody
) -> dict[str, Any]:
    values = {name: getattr(body, name) for name in body.model_fields_set}
    async with org_tx(ctx) as conn:
        row = await endpoints.update_endpoint(conn, ctx, endpoint_id, values, resolve)
    return {"endpoint": endpoints.present(row)}


@org_endpoint(
    router,
    "DELETE",
    "/settings/webhooks/{endpoint_id}",
    permission="org.settings.update",
    kind="write",
    isolation=other_org_webhook_read,
    status_code=204,
)
async def delete_webhook(ctx: OrgContextDep, endpoint_id: UUID) -> Response:
    async with org_tx(ctx) as conn:
        await endpoints.delete_endpoint(conn, ctx, endpoint_id)
    return Response(status_code=204)


async def _dispatch_soon(queue: JobQueue, org_id: UUID) -> None:
    """Send now rather than at the next minute; the cron picks it up if this fails. At most
    one such job per organization and minute (security review 2026-12-12): repeated clicks
    must not fill the worker. A click deduplicated away is sent by the minute's run (rows
    are claimed with SKIP LOCKED, so overlapping runs are safe)."""
    minute = int(time.time() // 60)
    try:
        await queue.enqueue(
            DISPATCH_JOB, org_id=org_id, _job_id=f"{DISPATCH_JOB}:{org_id}:{minute}"
        )
    except Exception:
        logger.warning("could not enqueue the webhook dispatch", exc_info=True)


@org_endpoint(
    router,
    "POST",
    "/settings/webhooks/{endpoint_id}/test",
    permission="org.settings.update",
    kind="write",
    isolation=other_org_webhook_read,
    status_code=202,
)
async def test_webhook(ctx: OrgContextDep, queue: QueueDep, endpoint_id: UUID) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        delivery_id = await endpoints.send_test(conn, ctx, endpoint_id)
    await _dispatch_soon(queue, ctx.org.id)
    return {"delivery_id": str(delivery_id)}


@org_endpoint(
    router,
    "GET",
    "/settings/webhooks/{endpoint_id}/deliveries",
    # The endpoint is looked up first, so another organization's id is 404 for anyone;
    # then only admins read the log.
    permission="records.read",
    kind="read",
    isolation=other_org_webhook_read,
)
async def list_webhook_deliveries(ctx: OrgContextDep, endpoint_id: UUID) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        if await endpoints.get_endpoint(conn, ctx.org.id, endpoint_id) is None:
            raise ApiError(404, "not_found")
        if not can(ctx, "org.settings.update"):
            raise forbidden()
        rows = await endpoints.list_deliveries(conn, ctx, endpoint_id)
    return {"deliveries": [endpoints.present_delivery(row) for row in rows]}


@org_endpoint(
    router,
    "POST",
    "/settings/webhooks/deliveries/{delivery_id}/retry",
    permission="org.settings.update",
    kind="write",
    isolation=other_org_delivery,
    status_code=202,
)
async def retry_webhook_delivery(
    ctx: OrgContextDep, queue: QueueDep, delivery_id: UUID
) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        row = await endpoints.retry_delivery(conn, ctx, delivery_id)
    await _dispatch_soon(queue, ctx.org.id)
    return {"delivery": endpoints.present_delivery(row)}
