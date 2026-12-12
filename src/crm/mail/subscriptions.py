"""Graph change-notification subscriptions per mailbox (#84).

Microsoft Graph tells the CRM that a mailbox folder changed, so replies and sent outreach
show up within a minute or two instead of at the next poll (#76, which stays as the safety
net). A notification carries no message data and is never trusted: the webhook only
verifies the subscription's `clientState` and asks for an ordinary sync of that mailbox.

- `ensure_for_mailbox`: one subscription per synced folder (inbox, sent items and the
  extra folders of #83); renews the ones that expire soon and replaces failed ones.
- `remove_for_mailbox`: `DELETE /subscriptions/{id}` before a mailbox is disconnected.
- `verify`: constant-time check of a notification's `clientState` against the stored
  SHA-256. The secret itself is never stored and never logged.

Subscription rows are per user, like the mailbox (row-level security on the owner); the
functions here run in `mail_sync_tx` for that user.
"""

import hashlib
import hmac
import logging
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Protocol, runtime_checkable
from uuid import UUID

from crm.core import clock
from crm.core.config import Settings
from crm.core.db import Database
from crm.mail import tokens
from crm.mail.graph.client import GraphError
from crm.mail.provider import MailProvider, ProviderContext
from crm.mail.repo.accounts import mail_sync_tx

logger = logging.getLogger("crm.mail.subscriptions")

MAIL_PATH = "/api/webhooks/graph/mail"
LIFECYCLE_PATH = "/api/webhooks/graph/lifecycle"
DEFAULT_FOLDERS = ("inbox", "sentitems")
# Graph allows 10,080 minutes for messages; 10,000 leaves a margin.
LIFETIME = timedelta(minutes=10_000)
# The daily job renews what expires within this window.
RENEW_WITHIN = timedelta(hours=48)
CLIENT_STATE_BYTES = 48  # 64 url-safe characters


@runtime_checkable
class SubscriptionProvider(Protocol):
    """The three Graph calls (crm.mail.graph.provider.GraphMailProvider has them)."""

    async def create_subscription(
        self,
        ctx: ProviderContext,
        *,
        folder_id: str,
        notification_url: str,
        lifecycle_url: str,
        client_state: str,
        expires_at: datetime,
    ) -> str: ...

    async def renew_subscription(
        self, ctx: ProviderContext, subscription_id: str, expires_at: datetime
    ) -> None: ...

    async def delete_subscription(self, ctx: ProviderContext, subscription_id: str) -> None: ...


@dataclass(frozen=True)
class Outcome:
    created: int = 0
    renewed: int = 0
    failed: int = 0


def new_client_state() -> str:
    return secrets.token_urlsafe(CLIENT_STATE_BYTES)


def hash_client_state(client_state: str) -> str:
    return hashlib.sha256(client_state.encode("utf-8")).hexdigest()


def verify(client_state: object, stored_hash: str) -> bool:
    """Whether the notification's clientState is the subscription's, in constant time."""
    if not isinstance(client_state, str) or not client_state:
        return False
    return hmac.compare_digest(hash_client_state(client_state), stored_hash)


def webhook_urls(settings: Settings) -> tuple[str, str]:
    base = settings.app_base_url.rstrip("/")
    return base + MAIL_PATH, base + LIFECYCLE_PATH


def webhooks_available(settings: Settings) -> bool:
    """Graph only delivers to a public https address: never from a developer's machine."""
    return settings.app_base_url.startswith("https://")


async def _folders(db: Database, user_id: UUID, mail_account_id: UUID) -> list[str]:
    async with mail_sync_tx(db, user_id) as conn:
        cur = await conn.execute(
            "select folder_id from mail_sync_cursors where mail_account_id = %s and user_id = %s",
            (mail_account_id, user_id),
        )
        synced = [row["folder_id"] for row in await cur.fetchall()]
    return list(dict.fromkeys([*DEFAULT_FOLDERS, *synced]))


async def _rows(db: Database, user_id: UUID, mail_account_id: UUID) -> list[dict[str, Any]]:
    async with mail_sync_tx(db, user_id) as conn:
        cur = await conn.execute(
            "select id, folder_id, provider_subscription_id, expires_at, status"
            " from mail_subscriptions where mail_account_id = %s and user_id = %s"
            " and status <> 'removed' order by created_at",
            (mail_account_id, user_id),
        )
        return list(await cur.fetchall())


async def _set_status(db: Database, user_id: UUID, row_id: UUID, status: str) -> None:
    async with mail_sync_tx(db, user_id) as conn:
        await conn.execute(
            "update mail_subscriptions set status = %s where id = %s and user_id = %s",
            (status, row_id, user_id),
        )


async def ensure_for_mailbox(
    db: Database,
    settings: Settings,
    provider: MailProvider,
    mail_account_id: UUID,
    user_id: UUID,
) -> Outcome:
    """Create the missing subscriptions of one mailbox, renew those expiring within
    RENEW_WITHIN and replace failed ones. A Graph error marks that folder `failed`; the
    next run tries again, and polling covers the mailbox meanwhile."""
    if not webhooks_available(settings) or not isinstance(provider, SubscriptionProvider):
        return Outcome()
    try:
        token = await tokens.get_valid_access_token(
            db, settings, provider, user_id, mail_account_id
        )
    except (tokens.MailReauthRequired, tokens.MailTokenUnavailable):
        return Outcome()
    ctx = ProviderContext(str(mail_account_id), token)
    notification_url, lifecycle_url = webhook_urls(settings)
    now = clock.now()
    expires_at = now + LIFETIME
    existing = {row["folder_id"]: row for row in await _rows(db, user_id, mail_account_id)}
    created = renewed = failed = 0

    for folder_id in await _folders(db, user_id, mail_account_id):
        row = existing.get(folder_id)
        if row is not None and row["status"] == "active":
            if row["expires_at"] - now > RENEW_WITHIN:
                continue
            try:
                await provider.renew_subscription(ctx, row["provider_subscription_id"], expires_at)
            except GraphError as error:
                # Gone at Microsoft (expired or removed): replace it below.
                logger.info("subscription renewal failed", extra={"code": error.code})
                await _set_status(db, user_id, row["id"], "removed")
            else:
                async with mail_sync_tx(db, user_id) as conn:
                    await conn.execute(
                        "update mail_subscriptions set expires_at = %s where id = %s"
                        " and user_id = %s",
                        (expires_at, row["id"], user_id),
                    )
                renewed += 1
                continue
        elif row is not None:
            await _set_status(db, user_id, row["id"], "removed")

        client_state = new_client_state()
        try:
            subscription_id = await provider.create_subscription(
                ctx,
                folder_id=folder_id,
                notification_url=notification_url,
                lifecycle_url=lifecycle_url,
                client_state=client_state,
                expires_at=expires_at,
            )
        except GraphError as error:
            logger.warning("subscription create failed", extra={"code": error.code})
            failed += 1
            continue
        async with mail_sync_tx(db, user_id) as conn:
            await conn.execute(
                "insert into mail_subscriptions (mail_account_id, user_id, folder_id,"
                " provider_subscription_id, client_state_hash, expires_at)"
                " values (%s, %s, %s, %s, %s, %s)",
                (
                    mail_account_id,
                    user_id,
                    folder_id,
                    subscription_id,
                    hash_client_state(client_state),
                    expires_at,
                ),
            )
        created += 1
    return Outcome(created, renewed, failed)


async def remove_for_mailbox(
    db: Database,
    settings: Settings,
    provider: MailProvider,
    mail_account_id: UUID,
    user_id: UUID,
) -> int:
    """Delete the mailbox's subscriptions at Microsoft and mark them removed. Best
    effort: a subscription that cannot be deleted expires by itself within a week, and
    its notifications find no active row. Call it while the credentials still exist."""
    rows = [row for row in await _rows(db, user_id, mail_account_id) if row["status"] == "active"]
    if not rows:
        return 0
    ctx: ProviderContext | None = None
    if isinstance(provider, SubscriptionProvider):
        try:
            token = await tokens.get_valid_access_token(
                db, settings, provider, user_id, mail_account_id
            )
            ctx = ProviderContext(str(mail_account_id), token)
        except (tokens.MailReauthRequired, tokens.MailTokenUnavailable):
            ctx = None
    for row in rows:
        if ctx is not None and isinstance(provider, SubscriptionProvider):
            try:
                await provider.delete_subscription(ctx, row["provider_subscription_id"])
            except GraphError as error:
                logger.info("subscription delete failed", extra={"code": error.code})
        await _set_status(db, user_id, row["id"], "removed")
    return len(rows)


async def work_list(db: Database, limit: int = 200) -> list[tuple[UUID, UUID]]:
    """Mailboxes with a subscription to create, renew or replace (ids only)."""
    async with db.transaction() as conn:
        cur = await conn.execute(
            "select mail_account_id, user_id from crm_mail_subscription_work(%s, %s)",
            (clock.now() + RENEW_WITHIN, limit),
        )
        return [(row["mail_account_id"], row["user_id"]) for row in await cur.fetchall()]


# --- the webhook's database access (no session: definer functions only) -------------------


async def verified_subscription(db: Database, notification: dict[str, Any]) -> str | None:
    """The subscription id when the notification's clientState is that subscription's."""
    subscription_id = notification.get("subscriptionId")
    if not isinstance(subscription_id, str) or not 0 < len(subscription_id) <= 200:
        return None
    async with db.transaction() as conn:
        cur = await conn.execute(
            "select client_state_hash from crm_mail_subscription_lookup(%s)", (subscription_id,)
        )
        row = await cur.fetchone()
    if row is None or not verify(notification.get("clientState"), row["client_state_hash"]):
        return None
    return subscription_id


async def _ids(db: Database, function: str, subscription_id: str) -> tuple[str, str] | None:
    statement = {
        "notified": "select mail_account_id, user_id from crm_mail_subscription_notified(%s)",
        "removed": "select mail_account_id, user_id from crm_mail_subscription_removed(%s)",
    }[function]
    async with db.transaction() as conn:
        cur = await conn.execute(statement.encode(), (subscription_id,))
        row = await cur.fetchone()
    return (str(row["mail_account_id"]), str(row["user_id"])) if row else None


async def mark_notified(db: Database, subscription_id: str) -> tuple[str, str] | None:
    """Flag the subscription's folder for a sync; (mail_account_id, user_id) for the job."""
    return await _ids(db, "notified", subscription_id)


async def mark_removed(db: Database, subscription_id: str) -> tuple[str, str] | None:
    """Graph removed the subscription: mark it; (mail_account_id, user_id) to recreate."""
    return await _ids(db, "removed", subscription_id)
