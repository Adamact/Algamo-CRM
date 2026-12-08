"""Extra Outlook folders to sync (#83).

GET /api/o/{org_slug}/mail/folders   the caller's own folder tree, live, with `selected`
                                     (an empty tree while no mailbox is active)
PUT /api/o/{org_slug}/mail/folders   {"folder_ids": [...]}: the caller's own mailbox only

Saving queues a sync of the mailbox, so a new folder's initial delta runs right away.
"""

import logging
from typing import Annotated, Any

from fastapi import Depends
from pydantic import BaseModel, ConfigDict, Field

from crm.auth.deps import get_settings_dep
from crm.core.config import Settings
from crm.core.errors import ApiError
from crm.mail import folders as service
from crm.mail import tokens
from crm.mail.provider import MailFolder, ProviderContext
from crm.mail.registry import get_mail_provider
from crm.mail.repo import accounts
from crm.tenant.context import OrgContext, OrgContextDep, no_support_session
from crm.tenant.endpoints import NO_RECORD_INPUT, org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import org_tx
from crm.worker.jobs.mail_sync import job_id_for
from crm.worker.queue import JobQueue, get_queue

logger = logging.getLogger("crm.mail.folders")

# A support session (#33) never touches a mailbox.
router = org_router(tags=["mail"], dependencies=[Depends(no_support_session)])
SettingsDep = Annotated[Settings, Depends(get_settings_dep)]
QueueDep = Annotated[JobQueue, Depends(get_queue)]
OWN = "the caller's own mailbox; no record ids as input"


class SelectionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    folder_ids: list[str] = Field(max_length=200)


async def _active_mailbox(ctx: OrgContext) -> dict[str, Any] | None:
    async with org_tx(ctx) as conn:
        mine = [
            a
            for a in await accounts.list_accounts(conn, ctx.user.id)
            if a["provider"] == "microsoft"
        ]
    return mine[0] if mine and mine[0]["status"] == "active" else None


async def _mailbox(ctx: OrgContext) -> dict[str, Any]:
    account = await _active_mailbox(ctx)
    if account is None:
        raise ApiError(409, "mailbox_not_active")
    return account


async def _live_folders(
    ctx: OrgContext, settings: Settings, account: dict[str, Any]
) -> list[MailFolder]:
    provider = get_mail_provider("microsoft", settings)
    try:
        token = await tokens.get_valid_access_token(
            ctx.db, settings, provider, ctx.user.id, account["id"]
        )
    except tokens.MailReauthRequired:
        raise ApiError(409, "needs_reauth") from None
    except tokens.MailTokenUnavailable:
        raise ApiError(503, "mailbox_unavailable") from None
    return await provider.list_folders(ProviderContext(str(account["id"]), token))


@org_endpoint(
    router,
    "GET",
    "/mail/folders",
    permission="records.read",
    kind="read",
    isolation=NO_RECORD_INPUT,
    reason=OWN,
)
async def list_folders(ctx: OrgContextDep, settings: SettingsDep) -> dict[str, Any]:
    account = await _active_mailbox(ctx)
    if account is None:  # nothing to pick from yet; saving still answers 409
        return service.tree([], [])
    folders = await _live_folders(ctx, settings, account)
    async with org_tx(ctx) as conn:
        selection = await service.current_selection(conn, ctx.user.id, account["id"])
    return service.tree(folders, selection)


@org_endpoint(
    router,
    "PUT",
    "/mail/folders",
    permission="records.read",
    kind="write",
    isolation=NO_RECORD_INPUT,
    reason=OWN,
)
async def save_folders(
    ctx: OrgContextDep, settings: SettingsDep, queue: QueueDep, body: SelectionBody
) -> dict[str, Any]:
    account = await _mailbox(ctx)
    folders = await _live_folders(ctx, settings, account)
    async with org_tx(ctx) as conn:
        await service.save_selection(conn, ctx.user.id, account["id"], folders, body.folder_ids)
        selection = await service.current_selection(conn, ctx.user.id, account["id"])
    try:
        await queue.enqueue(
            "mail_sync_mailbox",
            org_id=None,
            mail_account_id=account["id"],
            user_id=ctx.user.id,
            _job_id=job_id_for(account["id"]),
        )
    except Exception:  # the next 5-minute tick syncs the new folder
        logger.warning("could not enqueue a mail sync")
    return service.tree(folders, selection)
