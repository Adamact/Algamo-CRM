"""Newsletter signups (#143): the public endpoint the website's server posts to.

    POST /api/public/newsletter/signup/{endpoint_id}

Server to server: the browser never calls it, and it has no session or CSRF header. The
request is authenticated by `X-Algamo-Signature` (crm.inbound.signature, the scheme of
#123's forms) with the endpoint's secret. In order:

1. at most `newsletter_signup_ip` requests per IP prefix (429), a body of at most 8 KB (413);
2. the endpoint's organization through `crm_newsletter_signup_endpoint_org`, the only
   lookup made before the organization context is set: unknown, inactive and deleted
   endpoints are 404 alike;
3. under row-level security for that organization: the signature, else 401 with no detail;
4. at most 30 verified requests a minute per endpoint (429);
5. the JSON body (422 `invalid_payload` lists field names, never values): `consent_given`
   must be `true` and `consent_text_version` the endpoint's current or previous version;
6. the signup is stored, and the `newsletter_signup_process` job enqueued with ids only.

Every request that gets this far is answered `202 {"status": "received"}`: a new address,
a subscriber, a suppressed or an invalid address, a repeated `submission_id`, a filled-in
honeypot, or a sixth signup within the hour for the same address
(`newsletter_signup_email`). Nobody can learn from the answer whether an address is
subscribed. Why a signup went nowhere is in the endpoint's signup log only. Nothing from
the body is logged.
"""

import json
import logging
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from crm.audit.service import current_request
from crm.auth.deps import get_settings_dep
from crm.core import clock
from crm.core.config import Settings
from crm.core.db import Database
from crm.core.errors import ApiError
from crm.gdpr.email_hash import email_hash
from crm.inbound import signature
from crm.inbound.payload import field_names
from crm.newsletter import signup
from crm.newsletter.signup_endpoints import (
    consent_text_for,
    endpoint_org,
    get_endpoint,
    valid_secrets,
)
from crm.security import ratelimit
from crm.security.keyring import KeyringError, keyring_from_settings
from crm.tenant.tx import system_tx
from crm.worker.queue import JobQueue, get_queue

logger = logging.getLogger("crm.newsletter.signup")

router = APIRouter(
    tags=["newsletter"], dependencies=[Depends(ratelimit.rate_limit("newsletter_signup_ip"))]
)

MAX_BODY_BYTES = 8 * 1024
PATH = "/public/newsletter/signup/{endpoint_id}"
SYSTEM_ACTOR = "system:newsletter-signup"
RECEIVED = {"status": "received"}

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


def _payload(body: bytes) -> signup.SignupPayload:
    try:
        raw: Any = json.loads(body)
    except ValueError:
        raise ApiError(422, "invalid_payload", details={"fields": ["body"]}) from None
    if not isinstance(raw, dict):
        raise ApiError(422, "invalid_payload", details={"fields": ["body"]})
    try:
        return signup.SignupPayload.model_validate(raw)
    except ValidationError as error:
        raise ApiError(422, "invalid_payload", details={"fields": field_names(error)}) from None


async def _too_many_for_address(
    request: Request, settings: Settings, org_id: UUID, payload: signup.SignupPayload
) -> bool:
    """A sixth signup within the hour for the same address: stored as `rejected`, and
    answered like every other, so the limit reveals nothing. Counted per keyed hash."""
    address = signup.address_of(payload)
    if address is None:
        return False
    limit = ratelimit.limits(settings)["newsletter_signup_email"]
    decision = await ratelimit.get_rate_limiter(request).hit(
        "newsletter_signup_email", "endpoint", email_hash(settings, org_id, address), limit
    )
    return decision is not None and not decision.allowed


@router.post(PATH)
async def post_newsletter_signup(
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
    async with system_tx(db, org_id, signup.SOURCE) as conn:
        endpoint = await get_endpoint(conn, org_id, endpoint_id)
    if endpoint is None or not endpoint["is_active"]:
        raise ApiError(404, "not_found")
    try:
        keyring = keyring_from_settings(settings)
        secrets = valid_secrets(endpoint, keyring, clock.now())
    except KeyringError:
        # A missing or rotated-away key: the server's problem, logged without values.
        logger.error("newsletter signup endpoint secret cannot be decrypted")
        raise ApiError(503, "unavailable") from None
    if not signature.verify(
        request.headers.get(signature.HEADER), body, secrets, clock.now().timestamp()
    ):
        raise ApiError(401, "unauthorized")
    await ratelimit.check(request, settings, "newsletter_signup", key=str(endpoint_id))
    payload = _payload(body)
    if consent_text_for(endpoint, payload.consent_text_version) is None:
        raise ApiError(422, "invalid_payload", details={"fields": ["consent_text_version"]})
    rejected = (
        "rate_limited" if await _too_many_for_address(request, settings, org_id, payload) else None
    )
    async with system_tx(db, org_id, signup.SOURCE) as conn:
        signup_id = await signup.receive(
            conn, settings, keyring, org_id, endpoint_id, payload, rejected=rejected
        )
    if signup_id is not None:
        try:
            await queue.enqueue(
                signup.JOB,
                org_id=org_id,
                signup_id=str(signup_id),
                _job_id=f"{signup.JOB}:{signup_id}",
            )
        except Exception:
            # Stored as received: the daily expiry job enqueues it again.
            logger.warning("could not enqueue %s", signup.JOB, exc_info=True)
    return JSONResponse(RECEIVED, status_code=202)
