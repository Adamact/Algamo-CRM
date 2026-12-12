"""The `outreach_batch` job's work (#144): the drafts of one batch, one at a time.

- **One batch per mailbox at a time:** a session advisory lock on the mailbox. A second
  job for the same mailbox ends at once (`busy`) and the resume job tries it later.
- **Pacing:** at least `outreach_pace_seconds` (1 s) between two drafts.
- **Throttling:** the Graph client already waits out a 429/503 `Retry-After` twice; when
  Graph still refuses, the item waits `max(Retry-After, 2 s · 2^attempt)` plus jitter
  (at most 5 minutes) and is tried again, at most 5 attempts, then `failed`.
- **Reconnect:** a mailbox that needs signing in again ends the batch: every remaining
  item is `failed` (`needs_reauth`, "Anslut Outlook igen") and the batch
  `completed_with_errors`; "Försök igen" after reconnecting goes on.
- **Idempotent:** each item's draft id was generated with the item, and the draft service
  (#74) looks a draft up by that id before creating it. A job that dies between Graph
  creating the draft and the CRM storing it finds the draft again; it never makes two.
- **Before each draft** the skip rules run again: a contact suppressed or marked "Kontakta
  inte" since the batch started is `skipped`.

The drafts are created in the folder "CRM-utskick" (found or created once per mailbox and
remembered in `mail_accounts.outreach_folder_id`; made again if the member deleted it).
Nothing here can send: the draft service and the Graph client have no send call (R1, #68).
"""

import asyncio
import logging
import random
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

import httpx

from crm.audit.service import log_audit
from crm.core import clock
from crm.core.config import Settings
from crm.core.db import Database
from crm.core.errors import ApiError
from crm.mail import drafts as mail_drafts
from crm.mail import tokens
from crm.mail.graph.client import GraphError
from crm.mail.provider import MailProvider, ProviderContext
from crm.mail.registry import get_mail_provider
from crm.outreach import batch as batches
from crm.outreach.entity import BATCH
from crm.tenant.context import OrgContext, member_context
from crm.tenant.tx import org_tx, system_tx

logger = logging.getLogger("crm.outreach.runner")

MAX_ATTEMPTS = 5
BACKOFF_BASE_SECONDS = 2.0
BACKOFF_CAP_SECONDS = 300.0
# Draft failures worth another attempt: Graph throttling or unavailable, a timeout, a
# token that could not be read right now.
RETRY_REASONS = frozenset({"throttled", "provider_unavailable", "timeout", "token_unavailable"})


@dataclass
class Pace:
    """Time for the job: tests pass a fake that records the waits."""

    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep
    monotonic: Callable[[], float] = time.monotonic
    now: Callable[[], datetime] = clock.now


class StopBatch(Exception):
    """The mailbox needs signing in again, or the member left: the batch ends here."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def backoff_seconds(attempt: int, retry_after: float | None) -> float:
    """At least what Graph asked for; otherwise exponential, with up to 25 % jitter."""
    base = BACKOFF_BASE_SECONDS * 2 ** max(attempt - 1, 0)
    delay = max(base, retry_after or 0.0)
    delay += random.uniform(0, delay * 0.25)  # noqa: S311 - jitter, not security
    return max(min(delay, BACKOFF_CAP_SECONDS), retry_after or 0.0)


@asynccontextmanager
async def mailbox_lock(db: Database, mail_account_id: UUID) -> AsyncIterator[bool]:
    """A session advisory lock on the mailbox for the whole job, on a connection of its
    own (outside any transaction). Yields whether it was free."""
    key = f"outreach-mailbox:{mail_account_id}"
    async with db.pool.connection() as conn:
        await conn.set_autocommit(True)
        try:
            cur = await conn.execute(
                "select pg_try_advisory_lock(hashtextextended(%s, 0)) as held", (key,)
            )
            row = await cur.fetchone()
            held = bool(row and row["held"])
            try:
                yield held
            finally:
                if held:
                    await conn.execute("select pg_advisory_unlock(hashtextextended(%s, 0))", (key,))
        finally:
            await conn.set_autocommit(False)


async def run_batch(
    db: Database, settings: Settings, org_id: UUID, batch_id: UUID, pace: Pace | None = None
) -> str:
    """Make the batch's remaining drafts. Returns how it ended: `completed`,
    `completed_with_errors`, `cancelled`, `busy` (another batch has the mailbox) or
    `nothing` (not queued or running)."""
    pace = pace or Pace()
    async with system_tx(db, org_id) as conn:
        cur = await conn.execute(
            "select * from outreach_batches where organization_id = %s and id = %s"
            " and deleted_at is null",
            (org_id, batch_id),
        )
        batch = await cur.fetchone()
        if batch is None or batch["status"] not in batches.ACTIVE:
            return "nothing"
        ctx = await member_context(conn, db, org_id, batch["created_by_user_id"])
        if ctx is None:
            # The member left the organization: their mailbox is no longer theirs to use here.
            await _stop(conn, org_id, batch_id, None, "member_left")
            return await _finish(conn, None, dict(batch))
    async with mailbox_lock(db, batch["mail_account_id"]) as held:
        if not held:
            return "busy"
        return await _Run(ctx, settings, dict(batch), pace).run()


async def _stop(conn: Any, org_id: UUID, batch_id: UUID, user_id: UUID | None, reason: str) -> None:
    """Every item not yet made fails with `reason`."""
    await conn.execute(
        "update outreach_batch_items set status = 'failed', error = %s, next_attempt_at = null,"
        " updated_by_user_id = coalesce(%s, updated_by_user_id)"
        " where organization_id = %s and batch_id = %s and skip_reason is null"
        " and status in ('pending', 'creating')",
        (reason, user_id, org_id, batch_id),
    )


async def _finish(conn: Any, ctx: OrgContext | None, batch: dict[str, Any]) -> str:
    org_id, batch_id = batch["organization_id"], batch["id"]
    counts = await batches.store_counts(conn, org_id, batch_id)
    cur = await conn.execute(
        "select status from outreach_batches where organization_id = %s and id = %s",
        (org_id, batch_id),
    )
    current = await cur.fetchone()
    if current is None or current["status"] == "cancelled":
        return "cancelled"
    status = "completed_with_errors" if counts["failed"] else "completed"
    await conn.execute(
        "update outreach_batches set status = %s, finished_at = now()"
        " where organization_id = %s and id = %s",
        (status, org_id, batch_id),
    )
    metadata = {
        "batch_id": str(batch_id),
        "created": counts["created"],
        "skipped": counts["skipped"],
        "failed": counts["failed"],
    }
    if ctx is not None:
        await log_audit(conn, ctx, "outreach_batch.completed", (BATCH, batch_id), metadata)
    logger.info("outreach batch finished", extra={"batch_id": str(batch_id), **metadata})
    return status


class _Run:
    def __init__(
        self, ctx: OrgContext, settings: Settings, batch: dict[str, Any], pace: Pace
    ) -> None:
        self.ctx = ctx
        self.settings = settings
        self.batch = batch
        self.pace = pace
        self.provider: MailProvider = get_mail_provider("microsoft", settings)
        self.mailbox: UUID = batch["mail_account_id"]
        self.folder: str | None = None
        self.last_draft: float | None = None

    @property
    def org_id(self) -> UUID:
        return self.ctx.org.id

    async def run(self) -> str:
        async with org_tx(self.ctx) as conn:
            await conn.execute(
                "update outreach_batches set status = 'running' where organization_id = %s"
                " and id = %s and status = 'queued'",
                (self.org_id, self.batch["id"]),
            )
        try:
            while (item := await self._next()) is not None:
                wait = (
                    (item["next_attempt_at"] - self.pace.now()).total_seconds()
                    if item["next_attempt_at"]
                    else 0.0
                )
                if wait > 0:
                    await self.pace.sleep(wait)
                    continue
                await self._one(item)
        except StopBatch as stop:
            async with org_tx(self.ctx) as conn:
                await _stop(conn, self.org_id, self.batch["id"], self.ctx.user.id, stop.reason)
            logger.warning(
                "outreach batch stopped",
                extra={"batch_id": str(self.batch["id"]), "reason": stop.reason},
            )
        async with org_tx(self.ctx) as conn:
            return await _finish(conn, self.ctx, self.batch)

    async def _next(self) -> dict[str, Any] | None:
        """The next item to work on (the one that may go first), or None when the batch is
        done or was cancelled."""
        async with org_tx(self.ctx) as conn:
            cur = await conn.execute(
                "select status from outreach_batches where organization_id = %s and id = %s",
                (self.org_id, self.batch["id"]),
            )
            current = await cur.fetchone()
            if current is None or current["status"] not in batches.ACTIVE:
                return None
            cur = await conn.execute(
                "select * from outreach_batch_items where organization_id = %s"
                " and batch_id = %s and skip_reason is null"
                " and status in ('pending', 'creating')"
                " order by next_attempt_at nulls first, position limit 1",
                (self.org_id, self.batch["id"]),
            )
            row = await cur.fetchone()
            return dict(row) if row else None

    async def _token(self, force_refresh: bool = False) -> ProviderContext:
        try:
            token = await tokens.get_valid_access_token(
                self.ctx.db,
                self.settings,
                self.provider,
                self.ctx.user.id,
                self.mailbox,
                force_refresh=force_refresh,
            )
        except tokens.MailReauthRequired:
            raise StopBatch("needs_reauth") from None
        return ProviderContext(str(self.mailbox), token)

    async def _ensure_folder(self, *, again: bool = False) -> str:
        """ "CRM-utskick": remembered per mailbox, looked up (or made) on first use and
        after the member deleted it."""
        if self.folder is not None and not again:
            return self.folder
        if not again:
            async with org_tx(self.ctx) as conn:
                cur = await conn.execute(
                    "select outreach_folder_id from mail_accounts where id = %s",
                    (self.mailbox,),
                )
                row = await cur.fetchone()
            if row is not None and row["outreach_folder_id"]:
                self.folder = str(row["outreach_folder_id"])
                return self.folder
        try:
            folder = await self.provider.ensure_folder(await self._token(), batches.FOLDER_NAME)
        except GraphError as error:
            if error.status != 401:
                raise
            folder = await self.provider.ensure_folder(
                await self._token(force_refresh=True), batches.FOLDER_NAME
            )
        async with org_tx(self.ctx) as conn:
            await conn.execute(
                "update mail_accounts set outreach_folder_id = %s where id = %s",
                (folder, self.mailbox),
            )
            await conn.execute(
                "update outreach_batches set folder_id = %s where organization_id = %s and id = %s",
                (folder, self.org_id, self.batch["id"]),
            )
        self.folder = folder
        return folder

    async def _set(self, item_id: UUID, **values: Any) -> None:
        assignments = ", ".join(f"{column} = %s" for column in values)
        async with org_tx(self.ctx) as conn:
            await conn.execute(
                f"update outreach_batch_items set {assignments}, updated_by_user_id = %s"  # noqa: S608 - column names are this module's
                " where organization_id = %s and id = %s",
                (*values.values(), self.ctx.user.id, self.org_id, item_id),
            )
            await batches.store_counts(conn, self.org_id, self.batch["id"])

    async def _retry_later(
        self, item: dict[str, Any], reason: str, retry_after: float | None
    ) -> None:
        attempt = item["attempts"] + 1
        if attempt >= MAX_ATTEMPTS:
            await self._set(item["id"], status="failed", error=reason, attempts=attempt)
            return
        delay = backoff_seconds(attempt, retry_after)
        await self._set(
            item["id"],
            status="pending",
            error=reason,
            attempts=attempt,
            next_attempt_at=self.pace.now() + timedelta(seconds=delay),
        )

    async def _paced(self) -> None:
        if self.last_draft is None:
            return
        gap = self.settings.outreach_pace_seconds - (self.pace.monotonic() - self.last_draft)
        if gap > 0:
            await self.pace.sleep(gap)

    async def _one(self, item: dict[str, Any]) -> None:
        try:
            folder = await self._ensure_folder()
        except (GraphError, httpx.HTTPError, tokens.MailTokenUnavailable) as error:
            retry_after = error.retry_after if isinstance(error, GraphError) else None
            await self._retry_later(item, "folder_unavailable", retry_after)
            return
        prepared = await self._prepare(item)
        if prepared is None:
            return
        row, made, to, cc = prepared
        if row["status"] not in mail_drafts.RETRYABLE:
            # Made by an earlier run that stopped before it could store the item.
            await self._set(item["id"], status="created", error=None, next_attempt_at=None)
            return
        await self._paced()
        try:
            await mail_drafts.create_in_mailbox(
                self.ctx,
                self.settings,
                row,
                to,
                cc,
                retry=not made or item["attempts"] > 0 or item["status"] == "creating",
                folder_id=folder,
            )
        except ApiError as error:
            self.last_draft = self.pace.monotonic()
            await self._failed(item, error)
            return
        self.last_draft = self.pace.monotonic()
        await self._set(item["id"], status="created", error=None, next_attempt_at=None)

    async def _prepare(self, item: dict[str, Any]) -> tuple[dict[str, Any], bool, Any, Any] | None:
        """The skip rules once more, then the `email_drafts` row (or the one an earlier run
        made). None when the item is skipped or failed."""
        async with org_tx(self.ctx) as conn:
            reason = await batches.rule_reason(conn, self.ctx, self.settings, item)
            if reason is not None and not await self._has_draft(conn, item):
                await conn.execute(
                    "update outreach_batch_items set status = 'skipped', skip_reason = %s,"
                    " next_attempt_at = null, updated_by_user_id = %s"
                    " where organization_id = %s and id = %s",
                    (reason, self.ctx.user.id, self.org_id, item["id"]),
                )
                await batches.store_counts(conn, self.org_id, self.batch["id"])
                return None
            await conn.execute(
                "update outreach_batch_items set status = 'creating', updated_by_user_id = %s"
                " where organization_id = %s and id = %s",
                (self.ctx.user.id, self.org_id, item["id"]),
            )
            request = mail_drafts.DraftRequest(
                draft_id=item["email_draft_id"],
                contact_id=item["person_id"],
                to=(item["to_email"],),
                cc=(),
                subject=item["subject_override"] or item["subject"],
                body_text=item["body_override"] or item["body_text"],
                open_method="outlook_web",
                template_id=self.batch["template_id"],
                batch_id=self.batch["id"],
            )
            try:
                async with conn.transaction():
                    row, made = await mail_drafts.prepare(conn, self.ctx, self.settings, request)
            except ApiError as error:
                skip = _skip_for(error)
                if skip is None:
                    if error.code in ("reauth", "mailbox_not_linked"):
                        raise StopBatch("needs_reauth") from None
                    status, values = "failed", (error.code, None)
                else:
                    status, values = "skipped", (None, skip)
                await conn.execute(
                    "update outreach_batch_items set status = %s, error = %s,"
                    " skip_reason = coalesce(%s, skip_reason), updated_by_user_id = %s"
                    " where organization_id = %s and id = %s",
                    (status, *values, self.ctx.user.id, self.org_id, item["id"]),
                )
                await batches.store_counts(conn, self.org_id, self.batch["id"])
                return None
            to, cc = await mail_drafts.recipients(conn, self.ctx, row)
        return row, made, to, cc

    async def _has_draft(self, conn: Any, item: dict[str, Any]) -> bool:
        """Whether this item's draft row exists already: then the draft may be in Outlook,
        and the run finishes it instead of skipping it."""
        cur = await conn.execute(
            "select 1 from email_drafts where organization_id = %s and id = %s",
            (self.org_id, item["email_draft_id"]),
        )
        return await cur.fetchone() is not None

    async def _failed(self, item: dict[str, Any], error: ApiError) -> None:
        details = error.details or {}
        reason = str(details.get("reason") or error.code)
        if error.code == "reauth":
            raise StopBatch("needs_reauth")
        if error.code == "mailbox_unavailable":
            reason = "timeout" if error.status == 504 else "token_unavailable"
        if reason == "mailbox_not_found" and self.folder is not None:
            # The member deleted "CRM-utskick": make it again, then try the item again.
            self.folder = None
            with suppress(GraphError, httpx.HTTPError):
                await self._ensure_folder(again=True)
            await self._retry_later(item, "folder_missing", None)
            return
        if reason in RETRY_REASONS:
            retry_after = details.get("retry_after")
            await self._retry_later(
                item, reason, float(retry_after) if retry_after is not None else None
            )
            return
        await self._set(item["id"], status="failed", error=reason, attempts=item["attempts"] + 1)


def _skip_for(error: ApiError) -> str | None:
    """A refusal of the draft service that is a skip rule after all."""
    if error.code == "do_not_contact":
        return "do_not_contact"
    if error.code == "email_suppressed":
        return "suppressed"
    if error.code == "not_found":
        return "deleted"
    if error.code == "invalid_field" and (error.details or {}).get("field") == "to":
        # The address is no longer the contact's.
        return "no_email"
    return None


async def stalled_batches(db: Database, before: datetime) -> list[tuple[UUID, UUID]]:
    async with db.transaction() as conn:
        cur = await conn.execute(
            "select organization_id, batch_id from crm_outreach_stalled_batches(%s)", (before,)
        )
        return [(row["organization_id"], row["batch_id"]) for row in await cur.fetchall()]
