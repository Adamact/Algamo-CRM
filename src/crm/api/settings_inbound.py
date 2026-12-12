"""Inställningar → Inkommande formulär (#123): admins only (org.settings.update).

    GET   /api/o/{org_slug}/settings/inbound-forms
    POST  /api/o/{org_slug}/settings/inbound-forms                       {endpoint, secret}
    PATCH /api/o/{org_slug}/settings/inbound-forms/{endpoint_id}
    POST  /api/o/{org_slug}/settings/inbound-forms/{endpoint_id}/rotate-secret
                                                                         {endpoint, secret}
    GET   /api/o/{org_slug}/settings/inbound-forms/{endpoint_id}/submissions   (last 50)
    POST  /api/o/{org_slug}/settings/inbound-forms/{endpoint_id}/submissions/{submission_id}/retry

The secret is in the answer of a create and of "Skapa ny hemlighet" only. Changes to the
name, pipeline, stage, owner and "Aktiv" are in the field history; creation, changes and
renewals are audited (`inbound.endpoint_created`, `inbound.endpoint_updated`,
`inbound.secret_rotated`), retries as `inbound.submission_retried`.
"""

import logging
from typing import Annotated, Any
from uuid import UUID

from fastapi import Depends
from pydantic import BaseModel, ConfigDict, Field

from crm.audit.service import log_audit
from crm.auth.deps import get_settings_dep
from crm.auth.permissions import can, forbidden
from crm.core.config import Settings
from crm.core.errors import ApiError
from crm.inbound import endpoints, submissions
from crm.security.keyring import Keyring, KeyringError, keyring_from_settings
from crm.tenant.context import OrgContextDep
from crm.tenant.endpoints import NO_RECORD_INPUT, org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import org_tx
from crm.worker.queue import JobQueue, get_queue

router = org_router(tags=["inbound"])

SettingsDep = Annotated[Settings, Depends(get_settings_dep)]
QueueDep = Annotated[JobQueue, Depends(get_queue)]

logger = logging.getLogger("crm.inbound.settings")


def _keyring(settings: Settings) -> Keyring:
    """The keyring for a form's secret; no TOKEN_ENCRYPTION_KEYS is the server's problem:
    503, logged without values, never a 500."""
    try:
        return keyring_from_settings(settings)
    except KeyringError:
        logger.error("inbound form secrets cannot be encrypted: check TOKEN_ENCRYPTION_KEYS")
        raise ApiError(503, "unavailable") from None


class CreateBody(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str = Field(max_length=200)
    target_pipeline_id: UUID
    target_stage_id: UUID | None = None
    default_owner_user_id: UUID | None = None
    is_active: bool = True


class UpdateBody(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str | None = Field(default=None, max_length=200)
    target_pipeline_id: UUID | None = None
    target_stage_id: UUID | None = None
    default_owner_user_id: UUID | None = None
    is_active: bool | None = None


def other_org_endpoint(f: Any) -> dict[str, Any]:
    """Isolation fixture (#20): A's admin names organization B's endpoint."""
    return {"path": {"endpoint_id": f.b.inbound_endpoint.id}, "json": {"name": "Ändrad"}}


def other_org_endpoint_read(f: Any) -> dict[str, Any]:
    return {"path": {"endpoint_id": f.b.inbound_endpoint.id}}


def other_org_submission(f: Any) -> dict[str, Any]:
    return {
        "path": {
            "endpoint_id": f.b.inbound_endpoint.id,
            "submission_id": f.b.inbound_endpoint.submission_id,
        }
    }


@org_endpoint(
    router,
    "GET",
    "/settings/inbound-forms",
    permission="org.settings.update",
    kind="read",
    isolation=NO_RECORD_INPUT,
    reason="lists the caller's own organization's endpoints",
)
async def list_inbound_forms(ctx: OrgContextDep, settings: SettingsDep) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        rows = await endpoints.list_endpoints(conn, ctx)
        return {
            "endpoints": [
                await endpoints.present(conn, ctx, row, settings.app_base_url) for row in rows
            ]
        }


@org_endpoint(
    router,
    "POST",
    "/settings/inbound-forms",
    permission="org.settings.update",
    kind="write",
    isolation=NO_RECORD_INPUT,
    reason="creates an endpoint in the caller's own organization; its pipeline, stage and "
    "owner are checked against that organization",
    status_code=201,
)
async def create_inbound_form(
    ctx: OrgContextDep, settings: SettingsDep, body: CreateBody
) -> dict[str, Any]:
    values = body.model_dump()
    if "default_owner_user_id" not in body.model_fields_set:
        values.pop("default_owner_user_id")
    async with org_tx(ctx) as conn:
        row, secret = await endpoints.create_endpoint(conn, ctx, _keyring(settings), values)
        endpoint = await endpoints.present(conn, ctx, row, settings.app_base_url)
    return {"endpoint": endpoint, "secret": secret}


@org_endpoint(
    router,
    "PATCH",
    "/settings/inbound-forms/{endpoint_id}",
    permission="org.settings.update",
    kind="write",
    isolation=other_org_endpoint,
)
async def update_inbound_form(
    ctx: OrgContextDep, settings: SettingsDep, endpoint_id: UUID, body: UpdateBody
) -> dict[str, Any]:
    values = {name: getattr(body, name) for name in body.model_fields_set}
    async with org_tx(ctx) as conn:
        row = await endpoints.update_endpoint(conn, ctx, endpoint_id, values)
        return {"endpoint": await endpoints.present(conn, ctx, row, settings.app_base_url)}


@org_endpoint(
    router,
    "POST",
    "/settings/inbound-forms/{endpoint_id}/rotate-secret",
    permission="org.settings.update",
    kind="write",
    isolation=other_org_endpoint_read,
)
async def rotate_inbound_form_secret(
    ctx: OrgContextDep, settings: SettingsDep, endpoint_id: UUID
) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        row, secret = await endpoints.rotate_secret(conn, ctx, _keyring(settings), endpoint_id)
        endpoint = await endpoints.present(conn, ctx, row, settings.app_base_url)
    return {"endpoint": endpoint, "secret": secret}


@org_endpoint(
    router,
    "GET",
    "/settings/inbound-forms/{endpoint_id}/submissions",
    # The endpoint is looked up first, so another organization's id is 404 for anyone;
    # then only admins read the log.
    permission="records.read",
    kind="read",
    isolation=other_org_endpoint_read,
)
async def list_inbound_submissions(ctx: OrgContextDep, endpoint_id: UUID) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        if await endpoints.get_endpoint(conn, ctx.org.id, endpoint_id) is None:
            raise ApiError(404, "not_found")
        if not can(ctx, "org.settings.update"):
            raise forbidden()
        return {"submissions": await submissions.recent(conn, ctx.org.id, endpoint_id)}


@org_endpoint(
    router,
    "POST",
    "/settings/inbound-forms/{endpoint_id}/submissions/{submission_id}/retry",
    permission="org.settings.update",
    kind="write",
    isolation=other_org_submission,
    status_code=202,
)
async def retry_inbound_submission(
    ctx: OrgContextDep, queue: QueueDep, endpoint_id: UUID, submission_id: UUID
) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        await submissions.mark_for_retry(conn, ctx.org.id, endpoint_id, submission_id)
        await log_audit(
            conn,
            ctx,
            "inbound.submission_retried",
            target=("inbound_submission", submission_id),
            metadata={"endpoint_id": str(endpoint_id), "submission_id": str(submission_id)},
        )
    # A retry is a new job: the earlier run's id may still be in the result retention.
    await queue.enqueue(
        submissions.JOB,
        org_id=ctx.org.id,
        submission_id=str(submission_id),
    )
    return {"id": str(submission_id), "status": "received"}
