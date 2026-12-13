"""Inställningar → Nyhetsbrev → E-posttjänst (#141; the tab itself is #146). Admins only
(org.settings.update), for reading too.

    GET    /api/o/{org_slug}/settings/newsletter/esp            connection (masked key) + segments
    PUT    /api/o/{org_slug}/settings/newsletter/esp            connect, or change key or list
    DELETE /api/o/{org_slug}/settings/newsletter/esp            "Koppla från"
    POST   /api/o/{org_slug}/settings/newsletter/esp/test       "Testa anslutningen"
    POST   /api/o/{org_slug}/settings/newsletter/esp/sync       "Synka nu"
    GET    /api/o/{org_slug}/settings/newsletter/segments
    POST   /api/o/{org_slug}/settings/newsletter/segments
    PATCH  /api/o/{org_slug}/settings/newsletter/segments/{segment_id}
    DELETE /api/o/{org_slug}/settings/newsletter/segments/{segment_id}

The API key is checked against the ESP before it is stored and is never in an answer:
`api_key_hint` ("…ab12") is. A PUT without `api_key` keeps the stored one. The audience
list is an existing list id, or a name that the ESP creates (or finds). Every change is in
the field history and audited (`esp.*`); the ESP is reached outside the transaction.
"""

import logging
import time
from typing import Annotated, Any
from uuid import UUID

from fastapi import Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from crm.audit.service import log_audit
from crm.auth.deps import get_settings_dep
from crm.core import clock
from crm.core.config import Settings
from crm.core.errors import ApiError
from crm.esp import PROVIDERS, esp_client
from crm.esp.base import EspAuthError, EspError
from crm.newsletter import esp_connection as connections
from crm.newsletter import esp_events
from crm.newsletter.esp_sync import EspFactory, failure_code
from crm.security.keyring import keyring_or_unavailable
from crm.tenant.context import OrgContextDep
from crm.tenant.endpoints import NO_RECORD_INPUT, org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.scoped import update_scoped
from crm.tenant.tx import org_tx
from crm.worker.queue import JobQueue, get_queue

logger = logging.getLogger(__name__)
router = org_router(tags=["newsletter"])

SettingsDep = Annotated[Settings, Depends(get_settings_dep)]
QueueDep = Annotated[JobQueue, Depends(get_queue)]
SYNC_JOB = "esp_sync_org"


def get_esp_factory(request: Request) -> EspFactory:
    """The ESP client factory; tests put a fake on `app.state.esp_factory`."""
    factory: EspFactory = getattr(request.app.state, "esp_factory", esp_client)
    return factory


FactoryDep = Annotated[EspFactory, Depends(get_esp_factory)]


class ConnectionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider: str = Field(default="brevo", max_length=20)
    api_key: str | None = Field(default=None, max_length=connections.KEY_LIMIT)
    audience_list_id: str | None = Field(default=None, max_length=connections.LIST_ID_LIMIT)
    audience_list_name: str | None = Field(default=None, max_length=connections.LIST_NAME_LIMIT)


class SegmentBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(max_length=200)
    saved_view_id: str = Field(max_length=40)


class SegmentPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, max_length=200)
    saved_view_id: str | None = Field(default=None, max_length=40)
    is_active: bool | None = None


def other_org_segment(f: Any) -> dict[str, Any]:
    """Isolation fixture (#20): A's admin names organization B's segment."""
    return {"path": {"segment_id": f.b.newsletter_segment.id}, "json": {"name": "Ändrad"}}


def other_org_segment_delete(f: Any) -> dict[str, Any]:
    return {"path": {"segment_id": f.b.newsletter_segment.id}}


def esp_failed(error: EspError) -> ApiError:
    """The ESP refused or failed: 502 with a short code, never its message."""
    return ApiError(502, "esp_failed", details={"code": failure_code(error)})


async def _overview(ctx: OrgContextDep) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        row = await connections.get_connection(conn, ctx.org.id)
        segments = await connections.list_segments(conn, ctx.org.id)
    return {
        "connection": connections.present(row),
        "providers": list(PROVIDERS),
        "segments": [connections.present_segment(s) for s in segments],
    }


@org_endpoint(
    router,
    "GET",
    "/settings/newsletter/esp",
    permission="org.settings.update",
    kind="read",
    isolation=NO_RECORD_INPUT,
    reason="reads the caller's own organization's ESP connection",
)
async def get_esp(ctx: OrgContextDep) -> dict[str, Any]:
    return await _overview(ctx)


@org_endpoint(
    router,
    "PUT",
    "/settings/newsletter/esp",
    permission="org.settings.update",
    kind="write",
    isolation=NO_RECORD_INPUT,
    reason="connects the caller's own organization's ESP account; it names no record",
)
async def put_esp(
    ctx: OrgContextDep, settings: SettingsDep, factory: FactoryDep, body: ConnectionBody
) -> dict[str, Any]:
    if body.provider not in PROVIDERS:
        raise connections.invalid("provider")
    keyring = keyring_or_unavailable(settings, "ESP API keys")
    async with org_tx(ctx) as conn:
        current = await connections.get_connection(conn, ctx.org.id)
    connected = connections.is_connected(current)
    if body.api_key is not None:
        api_key = connections.clean_key(body.api_key)
    elif connected:
        assert current is not None  # noqa: S101 - is_connected
        api_key = connections.decrypt_key(keyring, current)
    else:
        raise connections.invalid("api_key", "required")
    list_name: str | None = None
    if body.audience_list_name is not None:
        list_name = connections.clean_list_name(body.audience_list_name)
    list_id: str | None = None
    if body.audience_list_id is not None:
        list_id = connections.clean_list_id(body.audience_list_id)
    elif list_name is None:
        if not connected:
            raise connections.invalid("audience_list_id", "required")
        assert current is not None  # noqa: S101 - is_connected
        list_id = current["audience_list_id"]
        list_name = current["audience_list_name"]

    client = factory(body.provider, api_key)
    try:
        await client.verify_credentials()
        if list_id is None:
            assert list_name is not None  # noqa: S101 - checked above
            list_id = await client.ensure_list(list_name)
    except EspAuthError:
        raise connections.invalid("api_key", "rejected") from None
    except EspError as error:
        raise esp_failed(error) from None
    finally:
        close = getattr(client, "aclose", None)
        if close is not None:
            await close()

    async with org_tx(ctx) as conn:
        await connections.save_connection(
            conn,
            ctx,
            keyring,
            provider=body.provider,
            api_key=api_key,
            audience_list_id=list_id,
            audience_list_name=list_name,
        )
    return await _overview(ctx)


@org_endpoint(
    router,
    "DELETE",
    "/settings/newsletter/esp",
    permission="org.settings.update",
    kind="write",
    isolation=NO_RECORD_INPUT,
    reason="disconnects the caller's own organization's ESP account",
)
async def delete_esp(ctx: OrgContextDep) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        pending = await connections.disconnect(conn, ctx)
    # Erased contacts the sync had not yet deleted in the ESP: the admin deletes them there.
    return {"pending_erasures": pending}


@org_endpoint(
    router,
    "POST",
    "/settings/newsletter/esp/test",
    permission="org.settings.update",
    kind="write",
    isolation=NO_RECORD_INPUT,
    reason="tests the caller's own organization's ESP connection",
)
async def test_esp(
    ctx: OrgContextDep, settings: SettingsDep, factory: FactoryDep
) -> dict[str, Any]:
    keyring = keyring_or_unavailable(settings, "ESP API keys")
    async with org_tx(ctx) as conn:
        row = await connections.get_connection(conn, ctx.org.id)
    if not connections.is_connected(row):
        raise ApiError(404, "not_found")
    assert row is not None  # noqa: S101 - is_connected
    client = factory(row["provider"], connections.decrypt_key(keyring, row))
    code: str | None = None
    try:
        await client.verify_credentials()
    except EspError as error:
        code = failure_code(error)
    finally:
        close = getattr(client, "aclose", None)
        if close is not None:
            await close()
    async with org_tx(ctx) as conn:
        await log_audit(
            conn,
            ctx,
            "esp.tested",
            target=(connections.ENTITY, row["id"]),
            metadata={"ok": code is None, "code": code},
        )
    return {"ok": code is None, "code": code}


@org_endpoint(
    router,
    "POST",
    "/settings/newsletter/esp/sync",
    permission="org.settings.update",
    kind="write",
    isolation=NO_RECORD_INPUT,
    reason="syncs the caller's own organization's newsletter lists",
    status_code=202,
)
async def sync_esp(ctx: OrgContextDep, queue: QueueDep) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        row = await connections.get_connection(conn, ctx.org.id)
        if not connections.is_connected(row):
            raise ApiError(404, "not_found")
        assert row is not None  # noqa: S101 - is_connected
        await connections.request_sync(conn, ctx.org.id)
        await log_audit(conn, ctx, "esp.sync_requested", target=(connections.ENTITY, row["id"]))
    # At most one such job per organization and minute; repeated clicks add nothing, and
    # the minute's cron runs a requested sync anyway if this enqueue fails.
    minute = int(time.time() // 60)
    try:
        await queue.enqueue(
            SYNC_JOB, org_id=ctx.org.id, _job_id=f"{SYNC_JOB}:{ctx.org.id}:{minute}"
        )
    except Exception:
        logger.warning("could not enqueue the newsletter sync", exc_info=True)
    return {"requested": True}


async def _register_webhook(
    ctx: OrgContextDep, settings: Settings, factory: EspFactory, *, rotate: bool
) -> dict[str, Any]:
    """A new token, registered with the ESP for this connection's URL (the ESP's existing
    webhook for the URL is updated), then only its hash is stored. The token is in no
    answer and no log."""
    keyring = keyring_or_unavailable(settings, "ESP API keys")
    async with org_tx(ctx) as conn:
        row = await connections.get_connection(conn, ctx.org.id)
    if not connections.is_connected(row):
        raise ApiError(404, "not_found")
    assert row is not None  # noqa: S101 - is_connected
    if rotate and row["webhook_registered_at"] is None:
        raise ApiError(409, "webhook_not_registered")
    token = esp_events.new_token()
    client = factory(row["provider"], connections.decrypt_key(keyring, row))
    try:
        webhook_id = await client.register_webhook(
            esp_events.webhook_url(settings, row["id"]), esp_events.WEBHOOK_EVENTS, token
        )
    except EspError as error:
        raise esp_failed(error) from None
    finally:
        close = getattr(client, "aclose", None)
        if close is not None:
            await close()
    async with org_tx(ctx) as conn:
        await update_scoped(
            conn,
            ctx,
            connections.TABLE,
            row["id"],
            {
                "webhook_token_hash": esp_events.token_hash(token),
                "webhook_id": webhook_id[:64],
                "webhook_registered_at": clock.now(),
            },
        )
        await log_audit(
            conn,
            ctx,
            "esp.webhook_rotated" if rotate else "esp.webhook_registered",
            target=(connections.ENTITY, row["id"]),
        )
    return await _overview(ctx)


@org_endpoint(
    router,
    "POST",
    "/settings/newsletter/esp/webhook",
    permission="org.settings.update",
    kind="write",
    isolation=NO_RECORD_INPUT,
    reason="registers the caller's own organization's ESP webhook",
)
async def register_webhook(
    ctx: OrgContextDep, settings: SettingsDep, factory: FactoryDep
) -> dict[str, Any]:
    """ "Registrera webhook"."""
    return await _register_webhook(ctx, settings, factory, rotate=False)


@org_endpoint(
    router,
    "POST",
    "/settings/newsletter/esp/webhook/rotate",
    permission="org.settings.update",
    kind="write",
    isolation=NO_RECORD_INPUT,
    reason="rotates the caller's own organization's ESP webhook token",
)
async def rotate_webhook(
    ctx: OrgContextDep, settings: SettingsDep, factory: FactoryDep
) -> dict[str, Any]:
    """ "Skapa ny webhook-nyckel": the old token stops working at once."""
    return await _register_webhook(ctx, settings, factory, rotate=True)


@org_endpoint(
    router,
    "GET",
    "/settings/newsletter/segments",
    permission="org.settings.update",
    kind="read",
    isolation=NO_RECORD_INPUT,
    reason="lists the caller's own organization's newsletter segments",
)
async def list_segments(ctx: OrgContextDep) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        rows = await connections.list_segments(conn, ctx.org.id)
    return {"segments": [connections.present_segment(row) for row in rows]}


@org_endpoint(
    router,
    "POST",
    "/settings/newsletter/segments",
    permission="org.settings.update",
    kind="write",
    isolation=NO_RECORD_INPUT,
    reason="creates a segment in the caller's own organization; its view is checked there",
    status_code=201,
)
async def create_segment(ctx: OrgContextDep, body: SegmentBody) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        row = await connections.create_segment(conn, ctx, body.model_dump())
    return {"segment": connections.present_segment(row)}


@org_endpoint(
    router,
    "PATCH",
    "/settings/newsletter/segments/{segment_id}",
    permission="org.settings.update",
    kind="write",
    isolation=other_org_segment,
)
async def update_segment(
    ctx: OrgContextDep, segment_id: UUID, body: SegmentPatch
) -> dict[str, Any]:
    values = {name: getattr(body, name) for name in body.model_fields_set}
    async with org_tx(ctx) as conn:
        row = await connections.update_segment(conn, ctx, segment_id, values)
    return {"segment": connections.present_segment(row)}


@org_endpoint(
    router,
    "DELETE",
    "/settings/newsletter/segments/{segment_id}",
    permission="org.settings.update",
    kind="write",
    isolation=other_org_segment_delete,
    status_code=204,
)
async def delete_segment(ctx: OrgContextDep, segment_id: UUID) -> Response:
    async with org_tx(ctx) as conn:
        await connections.delete_segment(conn, ctx, segment_id)
    return Response(status_code=204)
