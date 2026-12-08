"""Inkommande formulär (#123): the public endpoint a website's backend posts to.

    POST /api/inbound/forms/{endpoint_id}

No session and no CSRF header: the request is authenticated by `X-Algamo-Signature`
(crm.inbound.signature) with the endpoint's secret. In order:

1. at most `inbound_form_ip` requests per IP prefix (429), a body of at most 16 KB (413);
2. the endpoint's organization through `crm_inbound_endpoint_org`, the only lookup made
   before the organization context is set: unknown, inactive and deleted endpoints are
   404 alike;
3. under row-level security for that organization: the signature, else 401 with no detail;
4. at most 30 verified requests a minute per endpoint (429);
5. the JSON body (422 `invalid_payload` lists field names, never values);
6. the submission is stored as `received` (202 `{id}`), or a repeated `submission_id`
   answers 200 with the first row's id; the `process_inbound_submission` job is enqueued.

Nothing from the body is logged. The CRM never e-mails the lead: any auto-reply is the
website's own.
"""

import json
import logging
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from crm.audit.service import current_request
from crm.auth.deps import get_settings_dep
from crm.core import clock
from crm.core.config import Settings
from crm.core.db import Database
from crm.core.errors import ApiError
from crm.inbound import signature
from crm.inbound.endpoints import endpoint_org, get_endpoint, valid_secrets
from crm.inbound.payload import parse_payload
from crm.inbound.submissions import JOB, receive
from crm.security import ratelimit
from crm.security.keyring import KeyringError, keyring_from_settings
from crm.tenant.tx import system_tx
from crm.worker.queue import JobQueue, get_queue

logger = logging.getLogger("crm.inbound")

router = APIRouter(
    tags=["inbound"], dependencies=[Depends(ratelimit.rate_limit("inbound_form_ip"))]
)

MAX_BODY_BYTES = 16 * 1024
PATH = "/inbound/forms/{endpoint_id}"
SYSTEM_ACTOR = "system:inbound-form"

QueueDep = Annotated[JobQueue, Depends(get_queue)]
SettingsDep = Annotated[Settings, Depends(get_settings_dep)]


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


def _unauthorized() -> ApiError:
    return ApiError(401, "unauthorized")


@router.post(PATH)
async def post_inbound_form(
    endpoint_id: UUID, request: Request, settings: SettingsDep, queue: QueueDep
) -> JSONResponse:
    audit = current_request.get()
    if audit is not None:
        audit.extra["actor"] = SYSTEM_ACTOR
    body = await _body(request)
    db: Database = request.app.state.db
    org_id = await endpoint_org(db, endpoint_id)
    if org_id is None:
        raise ApiError(404, "not_found")
    async with system_tx(db, org_id) as conn:
        endpoint = await get_endpoint(conn, org_id, endpoint_id)
    if endpoint is None or not endpoint["is_active"]:
        raise ApiError(404, "not_found")
    try:
        secrets = valid_secrets(endpoint, keyring_from_settings(settings), clock.now())
    except KeyringError:
        # A missing or rotated-away key: the server's problem, logged without values.
        logger.error("inbound endpoint secret cannot be decrypted")
        raise ApiError(503, "unavailable") from None
    header = request.headers.get(signature.HEADER)
    if not signature.verify(header, body, secrets, clock.now().timestamp()):
        raise _unauthorized()
    await ratelimit.check(request, settings, "inbound_form", key=str(endpoint_id))
    try:
        raw: Any = json.loads(body)
    except ValueError:
        raise ApiError(422, "invalid_payload", details={"fields": ["body"]}) from None
    payload = parse_payload(raw)
    async with system_tx(db, org_id) as conn:
        submission_id, new = await receive(conn, org_id, endpoint_id, payload)
    if not new:
        return JSONResponse({"id": str(submission_id)}, status_code=200)
    try:
        await queue.enqueue(
            JOB,
            org_id=org_id,
            submission_id=str(submission_id),
            _job_id=f"{JOB}:{submission_id}",
        )
    except Exception:
        # Stored as received: after a few minutes "Senaste inskick" offers "Försök igen".
        logger.warning("could not enqueue %s", JOB, exc_info=True)
    return JSONResponse({"id": str(submission_id)}, status_code=202)
