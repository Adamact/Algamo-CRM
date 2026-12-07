"""Microsoft Graph change notifications (#84).

POST /api/webhooks/graph/mail        a mailbox folder changed
POST /api/webhooks/graph/lifecycle   reauthorizationRequired, subscriptionRemoved, missed

Public: Microsoft calls them without a session, so they are CSRF-exempt, rate limited per
IP and accept small JSON bodies only. Graph's timing rules are strict (validation within
10 seconds, an answer within 3), so a handler never calls Graph and never reads mail: it
verifies each notification's `clientState` against the subscription's stored hash, asks
for an ordinary sync of that mailbox and enqueues the sync job. Nothing else in the
payload is used, and nothing from it is logged.

A notification that does not verify is ignored and still answered 202, so the endpoint
tells a prober nothing.
"""

import json
import logging
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request, Response

from crm.audit.service import current_request
from crm.core.db import Database
from crm.mail import subscriptions
from crm.security.ratelimit import rate_limit
from crm.worker.jobs.mail_sync import job_id_for
from crm.worker.queue import JobQueue, get_queue

logger = logging.getLogger("crm.mail.webhook")

router = APIRouter(tags=["mail"], dependencies=[Depends(rate_limit("graph_webhook"))])

MAX_BODY_BYTES = 64 * 1024
MAX_NOTIFICATIONS = 100
MAX_TOKEN_CHARS = 2000
# Who these requests act as in the audit log (they have no session).
SYSTEM_ACTOR = "system:graph-webhook"

QueueDep = Annotated[JobQueue, Depends(get_queue)]


def _validation(request: Request) -> Response | None:
    """Graph's handshake when a subscription is created or renewed: echo the token back
    as plain text. Plain text is never interpreted by a browser as markup."""
    token = request.query_params.get("validationToken")
    if token is None:
        return None
    return Response(
        content=token[:MAX_TOKEN_CHARS],
        status_code=200,
        media_type="text/plain",
        headers={"X-Content-Type-Options": "nosniff"},
    )


async def _notifications(request: Request) -> list[dict[str, Any]] | None:
    """The `value` list of the body; None when the body is too large (413)."""
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > MAX_BODY_BYTES:
        return None
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_BODY_BYTES:
            return None
    try:
        payload = json.loads(body or b"null")
    except ValueError:
        return []
    value = payload.get("value") if isinstance(payload, dict) else None
    if not isinstance(value, list):
        return []
    return [item for item in value[:MAX_NOTIFICATIONS] if isinstance(item, dict)]


def _mark_actor() -> None:
    audit = current_request.get()
    if audit is not None:
        audit.extra["actor"] = SYSTEM_ACTOR


async def _request_sync(db: Database, queue: JobQueue, subscription_ids: set[str]) -> int:
    """Flag each verified subscription's mailbox and enqueue one sync per mailbox."""
    mailboxes: dict[str, str] = {}
    for subscription_id in sorted(subscription_ids):
        ids = await subscriptions.mark_notified(db, subscription_id)
        if ids is not None:
            mailboxes[ids[0]] = ids[1]
    for mail_account_id, user_id in mailboxes.items():
        try:
            await queue.enqueue(
                "mail_sync_mailbox",
                org_id=None,  # a mailbox job, per user: not org-scoped
                mail_account_id=mail_account_id,
                user_id=user_id,
                _job_id=job_id_for(mail_account_id),
            )
        except Exception:
            # The flag is set: the next poll syncs the mailbox.
            logger.warning("could not enqueue mail_sync_mailbox", exc_info=True)
    return len(mailboxes)


# Graph batches notifications for a few subscriptions at most; more distinct ids in one
# request are not ours. Each costs a database lookup (security review 2026-12-06, low #6).
MAX_DISTINCT_SUBSCRIPTIONS = 20


def _distinct(
    notifications: list[dict[str, Any]], key: tuple[str, ...] = ("subscriptionId",)
) -> list[dict[str, Any]]:
    """One notification per subscription (and lifecycle event), at most
    MAX_DISTINCT_SUBSCRIPTIONS subscriptions: a repeated id is checked once."""
    seen: dict[tuple[Any, ...], dict[str, Any]] = {}
    subscriptions_seen: set[Any] = set()
    for notification in notifications:
        if not isinstance(notification, dict):
            continue
        subscription_id = notification.get("subscriptionId")
        if subscription_id not in subscriptions_seen:
            if len(subscriptions_seen) >= MAX_DISTINCT_SUBSCRIPTIONS:
                continue
            subscriptions_seen.add(subscription_id)
        seen.setdefault(tuple(notification.get(k) for k in key), notification)
    return list(seen.values())


def _accepted() -> Response:
    return Response(status_code=202)


@router.post("/webhooks/graph/mail")
async def graph_mail(request: Request, queue: QueueDep) -> Response:
    if (handshake := _validation(request)) is not None:
        return handshake
    _mark_actor()
    notifications = await _notifications(request)
    if notifications is None:
        return Response(status_code=413)
    db: Database = request.app.state.db
    verified = {
        subscription_id
        for notification in _distinct(notifications)
        if (subscription_id := await subscriptions.verified_subscription(db, notification))
        is not None
    }
    synced = await _request_sync(db, queue, verified)
    logger.info(
        "graph notifications",
        extra={"received": len(notifications), "verified": len(verified), "mailboxes": synced},
    )
    return _accepted()


@router.post("/webhooks/graph/lifecycle")
async def graph_lifecycle(request: Request, queue: QueueDep) -> Response:
    """`missed` and `reauthorizationRequired`: sync now (the daily job renews).
    `subscriptionRemoved`: mark it removed, create a new one in the background, sync."""
    if (handshake := _validation(request)) is not None:
        return handshake
    _mark_actor()
    notifications = await _notifications(request)
    if notifications is None:
        return Response(status_code=413)
    db: Database = request.app.state.db
    to_sync: set[str] = set()
    to_recreate: dict[str, str] = {}
    for notification in _distinct(notifications, key=("subscriptionId", "lifecycleEvent")):
        subscription_id = await subscriptions.verified_subscription(db, notification)
        if subscription_id is None:
            continue
        event = notification.get("lifecycleEvent")
        if event == "subscriptionRemoved":
            ids = await subscriptions.mark_removed(db, subscription_id)
            if ids is not None:
                to_recreate[ids[0]] = ids[1]
        elif event in ("missed", "reauthorizationRequired"):
            to_sync.add(subscription_id)
            if event == "reauthorizationRequired":
                ids = await subscriptions.mark_notified(db, subscription_id)
                if ids is not None:
                    to_recreate[ids[0]] = ids[1]
    await _request_sync(db, queue, to_sync)
    for mail_account_id, user_id in to_recreate.items():
        try:
            # Renews what Graph asked to reauthorize and replaces what it removed.
            await queue.enqueue(
                "mail_subscribe_mailbox",
                org_id=None,
                mail_account_id=mail_account_id,
                user_id=user_id,
                _job_id=f"mail-subscribe:{mail_account_id}",
            )
            await queue.enqueue(
                "mail_sync_mailbox",
                org_id=None,
                mail_account_id=mail_account_id,
                user_id=user_id,
                _job_id=job_id_for(mail_account_id),
            )
        except Exception:
            logger.warning("could not enqueue after a lifecycle notification", exc_info=True)
    return _accepted()
