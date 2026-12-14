"""An IMAP mailbox (#126) for members whose email is neither Microsoft nor Google.

GET  /api/o/{org_slug}/mail/imap              the "Anslut via IMAP" card (never the password)
POST /api/o/{org_slug}/mail/imap              connect: test (TLS, LOGIN, LIST, Drafts) and save
POST /api/o/{org_slug}/mail/imap/link         use the IMAP mailbox in this organization too
PUT  /api/o/{org_slug}/mail/imap/password     "Uppdatera lösenord": tested, then stored
POST /api/o/{org_slug}/mail/imap/disconnect   "Koppla från IMAP": everywhere, password deleted
POST /api/o/{org_slug}/mail/imap/sync         "Synka nu": at most once a minute (429 otherwise)

Only the caller's own mailbox, in the caller's own organization: no record ids as input.
Errors are codes (R5): `imap_auth_failed` ("Kunde inte logga in - kontrollera användarnamn
och lösenord"), `imap_unreachable` with `details.port` ("Servern svarar inte på port 993"),
`imap_tls_failed`, `imap_host_not_found`, `imap_host_not_allowed`, `imap_protocol`, 409
`imap_drafts_folder_required` with `details.folders`. There is no SMTP and no send (R1).
"""

import logging
from datetime import datetime, timedelta
from typing import Annotated, Any

from fastapi import Depends
from pydantic import BaseModel, ConfigDict, Field

from crm.auth.deps import get_settings_dep
from crm.core import clock
from crm.core.config import Settings
from crm.core.errors import ApiError
from crm.mail import disconnect_service
from crm.mail.imap import repo, service
from crm.security.ratelimit import rate_limit
from crm.tenant.context import OrgContextDep, no_support_session
from crm.tenant.endpoints import NO_RECORD_INPUT, org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import org_tx
from crm.worker.jobs.imap_sync import job_id_for
from crm.worker.queue import JobQueue, get_queue

logger = logging.getLogger("crm.mail.imap")

# A support session (#33) never touches a mailbox.
router = org_router(tags=["mail"], dependencies=[Depends(no_support_session)])

OWN = "the caller's own IMAP mailbox in the caller's own organization; no record ids as input"
SYNC_NOW_INTERVAL = timedelta(minutes=1)
SettingsDep = Annotated[Settings, Depends(get_settings_dep)]
QueueDep = Annotated[JobQueue, Depends(get_queue)]


class ConnectBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email_address: str = Field(max_length=320)
    host: str = Field(max_length=253)
    port: int = Field(default=993, ge=1, le=65535)
    username: str = Field(max_length=service.USERNAME_LIMIT)
    password: str = Field(max_length=service.PASSWORD_LIMIT, repr=False)
    # The folder the member chose when no Drafts folder was found (decoded name).
    drafts_folder: str | None = Field(default=None, max_length=500)


class PasswordBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    password: str = Field(max_length=service.PASSWORD_LIMIT, repr=False)


@org_endpoint(
    router,
    "GET",
    "/mail/imap",
    permission="records.read",
    kind="read",
    isolation=NO_RECORD_INPUT,
    reason=OWN,
)
async def imap_card(ctx: OrgContextDep) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        return await service.card(conn, ctx.user.id, ctx.org.id)


@org_endpoint(
    router,
    "POST",
    "/mail/imap",
    permission="records.read",
    kind="write",
    isolation=NO_RECORD_INPUT,
    reason=OWN,
    dependencies=[Depends(rate_limit("imap_connect"))],
)
async def connect(ctx: OrgContextDep, settings: SettingsDep, body: ConnectBody) -> dict[str, Any]:
    return await service.connect_mailbox(
        ctx.db,
        settings,
        user_id=ctx.user.id,
        org_id=ctx.org.id,
        request=service.ConnectRequest(
            email_address=body.email_address,
            host=body.host,
            port=body.port,
            username=body.username,
            password=body.password,
            drafts_folder=body.drafts_folder,
        ),
    )


@org_endpoint(
    router,
    "POST",
    "/mail/imap/link",
    permission="records.read",
    kind="write",
    isolation=NO_RECORD_INPUT,
    reason=OWN,
)
async def link_here(ctx: OrgContextDep) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        return await service.link_here(conn, ctx.user.id, ctx.org.id)


@org_endpoint(
    router,
    "PUT",
    "/mail/imap/password",
    permission="records.read",
    kind="write",
    isolation=NO_RECORD_INPUT,
    reason=OWN,
    dependencies=[Depends(rate_limit("imap_connect"))],
)
async def update_password(
    ctx: OrgContextDep, settings: SettingsDep, body: PasswordBody
) -> dict[str, Any]:
    return await service.update_password(
        ctx.db, settings, user_id=ctx.user.id, org_id=ctx.org.id, password=body.password
    )


@org_endpoint(
    router,
    "POST",
    "/mail/imap/disconnect",
    permission="records.read",
    kind="write",
    isolation=NO_RECORD_INPUT,
    reason=OWN,
)
async def disconnect(ctx: OrgContextDep) -> dict[str, Any]:
    await disconnect_service.disconnect(ctx.db, ctx.user.id, ctx.org.id, provider="imap")
    return dict(service.NOT_CONNECTED)


def _requested_at(account: dict[str, Any]) -> datetime | None:
    value = (account.get("provider_metadata") or {}).get("sync_requested_at")
    try:
        return datetime.fromisoformat(value) if value else None
    except ValueError:
        return None


@org_endpoint(
    router,
    "POST",
    "/mail/imap/sync",
    permission="records.read",
    kind="write",
    isolation=NO_RECORD_INPUT,
    reason=OWN,
)
async def sync_now(ctx: OrgContextDep, queue: QueueDep) -> dict[str, Any]:
    now = clock.now()
    async with org_tx(ctx) as conn:
        account = await repo.get_account(conn, ctx.user.id)
        if account is None or account["status"] != "active":
            raise ApiError(409, "mailbox_not_active")
        previous = _requested_at(account)
        if previous is not None and now - previous < SYNC_NOW_INTERVAL:
            raise ApiError(429, "sync_rate_limited", headers={"Retry-After": "60"})
        await conn.execute(
            "update mail_accounts set provider_metadata = provider_metadata"
            " || jsonb_build_object('sync_requested_at', %s::text)"
            " where id = %s and user_id = %s",
            (now.isoformat(), account["id"], ctx.user.id),
        )
    try:
        await queue.enqueue(
            "imap_sync_mailbox",
            org_id=None,
            mail_account_id=str(account["id"]),
            user_id=str(ctx.user.id),
            _job_id=job_id_for(account["id"]),
        )
        queued = True
    except Exception:  # the next tick polls the mailbox anyway
        logger.warning("could not enqueue an imap poll")
        queued = False
    return {"queued": queued}
