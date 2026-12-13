"""ESP webhooks (#142): where the organization's ESP posts unsubscribes, bounces,
complaints and list additions.

    POST /api/webhooks/esp/{connection_id}

No session and no CSRF header: the request carries `Authorization: Bearer <token>`, the
per-connection token the CRM registered with the ESP (stored only as its SHA-256). Brevo
signs nothing, so the token is the authentication. In order:

1. the sender's address is in ESP_WEBHOOK_ALLOWED_NETWORKS when that is set (else 401),
   at most `esp_webhook_ip` requests per IP prefix (429), a body of at most 64 KB (413);
2. the connection's organization and token hash through `crm_esp_webhook_connection`,
   the only lookup made before the organization context is set: unknown, disconnected
   and deleted connections, and ones without a webhook, are 404 alike;
3. the token, compared in constant time, else 401 with no detail;
4. at most 600 verified requests a minute per connection (429);
5. the JSON body (a single event or a list of at most 100; 422 `invalid_payload`);
6. each event is stored once and acknowledged with 200; the actionable ones are applied
   by the `esp_webhook_process` job.

Nothing from the body is logged, and nothing is stored before the token matched.
"""

import ipaddress
import json
import logging
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from crm.audit.service import current_request
from crm.auth.deps import get_settings_dep
from crm.core.config import Settings
from crm.core.db import Database
from crm.core.errors import ApiError
from crm.newsletter.esp_events import (
    JOB,
    SOURCE,
    InvalidPayload,
    parse_events,
    receive,
    token_matches,
    webhook_connection,
)
from crm.security import ratelimit
from crm.security.keyring import KeyringError, keyring_from_settings
from crm.tenant.tx import system_tx
from crm.worker.queue import JobQueue, get_queue

logger = logging.getLogger("crm.newsletter.esp_webhooks")

router = APIRouter(
    tags=["newsletter"], dependencies=[Depends(ratelimit.rate_limit("esp_webhook_ip"))]
)

MAX_BODY_BYTES = 64 * 1024
PATH = "/webhooks/esp/{connection_id}"
SYSTEM_ACTOR = "system:esp-webhook"

QueueDep = Annotated[JobQueue, Depends(get_queue)]
SettingsDep = Annotated[Settings, Depends(get_settings_dep)]


def _unauthorized() -> ApiError:
    return ApiError(401, "unauthorized")


def _allowed_networks(settings: Settings) -> list[ipaddress.IPv4Network | ipaddress.IPv6Network]:
    return [
        ipaddress.ip_network(part.strip(), strict=False)
        for part in settings.esp_webhook_allowed_networks.split(",")
        if part.strip()
    ]


def _sender_allowed(request: Request, settings: Settings) -> bool:
    networks = _allowed_networks(settings)
    if not networks:
        return True
    host = request.client.host if request.client else None
    try:
        address = ipaddress.ip_address(host) if host else None
    except ValueError:
        return False
    return address is not None and any(address in network for network in networks)


async def _body(request: Request) -> bytes:
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > MAX_BODY_BYTES:
        raise ApiError(413, "payload_too_large")
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_BODY_BYTES:
            raise ApiError(413, "payload_too_large")
    return body


@router.post(PATH)
async def post_esp_webhook(
    connection_id: UUID, request: Request, settings: SettingsDep, queue: QueueDep
) -> JSONResponse:
    audit = current_request.get()
    if audit is not None:
        audit.extra["actor"] = SYSTEM_ACTOR
    if not _sender_allowed(request, settings):
        raise _unauthorized()
    body = await _body(request)
    db: Database = request.app.state.db
    found = await webhook_connection(db, connection_id)
    if found is None:
        raise ApiError(404, "not_found")
    org_id, stored_hash = found
    if not token_matches(request.headers.get("authorization"), stored_hash):
        raise _unauthorized()
    await ratelimit.check(request, settings, "esp_webhook", key=str(connection_id))
    try:
        events = parse_events(json.loads(body))
    except (ValueError, InvalidPayload):
        raise ApiError(422, "invalid_payload") from None

    try:
        keyring = keyring_from_settings(settings)
    except KeyringError:
        logger.error("esp webhook: the encryption keys are missing")
        raise ApiError(503, "unavailable") from None
    queued: list[UUID] = []
    async with system_tx(db, org_id, SOURCE) as conn:
        for event in events:
            event_id = await receive(conn, settings, keyring, org_id, connection_id, event)
            if event_id is not None:
                queued.append(event_id)
    for event_id in queued:
        try:
            await queue.enqueue(JOB, org_id=org_id, event_id=event_id, _job_id=f"{JOB}:{event_id}")
        except Exception:
            # Stored unprocessed: the nightly run applies it (crm.newsletter.esp_events).
            logger.warning("could not enqueue %s", JOB, exc_info=True)
    return JSONResponse({"received": len(events), "queued": len(queued)}, status_code=200)
