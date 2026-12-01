"""The mail sync engine (#76): one run for one mailbox.

    outcome = await sync_mailbox(db, settings, provider, ingestor, mail_account_id, user_id)

1. **Lease.** `mail_accounts.sync_locked_until = now() + 5 min`, only if it is free: two
   workers (or a restart mid-run) never process the same mailbox at once.
2. **Token** from `get_valid_access_token` (#70); a mailbox that needs a new sign-in stops.
3. **Links.** Every active organization link with sync enabled. The mailbox is fetched
   once and the ingestor gets all of them (#77 decides what each organization stores).
4. **Folders** (`inbox`, `sentitems`), one Graph request at a time:
   - a stored `next_link` resumes an interrupted pass, a `delta_link` asks for changes
     only, otherwise an initial pass filtered to the last `backfill_days`;
   - after each page the next link is stored, so a run cut off by its time budget (240 s)
     continues on the next tick without ingesting a page twice;
   - at the end the delta link is stored.
5. **Errors.** 410 / `SyncStateNotFound` / `resyncRequired` restarts the folder's
   initial sync. 429/503 sets `throttled_until` from `Retry-After`. 401 refreshes the
   token once, then `needs_reauth`. Five failures in a row set `status_reason =
   'sync_failing'` (the settings page says so and that it retries).
6. **Backfill.** A link added after the mailbox's first sync (`backfill_status =
   'pending'`) gets a one-off plain listing for that organization only, then `done`.
7. The lease is released and `last_synced_at` set.

Logs carry counts, durations and error codes only: never addresses, subjects or bodies.
"""

import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import timedelta
from functools import partial
from typing import Literal
from uuid import UUID

from crm.core import clock
from crm.core.config import Settings
from crm.core.db import Database
from crm.mail import tokens
from crm.mail.graph.client import GraphError
from crm.mail.graph.provider import UnexpectedCursor
from crm.mail.provider import (
    WELL_KNOWN_FOLDERS,
    MailProvider,
    MessagePage,
    ProviderContext,
    ProviderMessage,
)
from crm.mail.repo.accounts import mail_sync_tx
from crm.mail.sync import cursors_repo as cursors
from crm.mail.sync.ingest_port import MessageIngestor, SyncAccount, SyncLink
from crm.mail.sync.settings import DEFAULT_BACKFILL_DAYS, MAX_BACKFILL_DAYS
from crm.tenant.tx import Connection, set_context

logger = logging.getLogger("crm.mail.sync")

LEASE = timedelta(minutes=5)
TIME_BUDGET_SECONDS = 240.0
MAX_CONSECUTIVE_FAILURES = 5
DEFAULT_THROTTLE_SECONDS = 60.0
RESYNC_CODES = frozenset({"SyncStateNotFound", "resyncRequired", "SyncStateInvalid"})

Status = Literal["synced", "partial", "locked", "needs_reauth", "unavailable", "no_links"]


@dataclass
class SyncOutcome:
    status: Status
    pages: int = 0
    messages: int = 0
    folders: dict[str, str] = field(default_factory=dict)


class _StopMailbox(Exception):
    """The whole mailbox stops for this run (sign-in needed)."""


async def _acquire_lease(db: Database, account: SyncAccount) -> bool:
    async with mail_sync_tx(db, account.user_id) as conn:
        cur = await conn.execute(
            "update mail_accounts set sync_locked_until = now() + %s"
            " where id = %s and user_id = %s and status = 'active' and deleted_at is null"
            " and (sync_locked_until is null or sync_locked_until < now()) returning id",
            (LEASE, account.mail_account_id, account.user_id),
        )
        return await cur.fetchone() is not None


async def _release_lease(db: Database, account: SyncAccount, synced: bool) -> None:
    async with mail_sync_tx(db, account.user_id) as conn:
        await conn.execute(
            "update mail_accounts set sync_locked_until = null,"
            " last_synced_at = case when %s then now() else last_synced_at end"
            " where id = %s and user_id = %s",
            (synced, account.mail_account_id, account.user_id),
        )


async def active_links(db: Database, account: SyncAccount) -> list[SyncLink]:
    """The mailbox's active, syncing links with each organization's backfill window.
    Read per organization (the links are org-scoped)."""
    found: list[SyncLink] = []
    async with mail_sync_tx(db, account.user_id) as conn:
        cur = await conn.execute(
            "select crm_mail_link_orgs(%s) as org_id", (account.mail_account_id,)
        )
        org_ids = [row["org_id"] for row in await cur.fetchall()]
        for org_id in org_ids:
            await _org_context(conn, org_id, account.user_id)
            cur = await conn.execute(
                "select l.id, l.backfill_status,"
                " coalesce((o.settings -> 'mail' ->> 'backfill_days')::int, %s) as days"
                " from mail_account_org_links l join organizations o on o.id = l.organization_id"
                " where l.organization_id = %s and l.mail_account_id = %s"
                " and l.deleted_at is null and l.status = 'active' and l.sync_enabled",
                (DEFAULT_BACKFILL_DAYS, org_id, account.mail_account_id),
            )
            for row in await cur.fetchall():
                days = max(1, min(int(row["days"]), MAX_BACKFILL_DAYS))
                found.append(SyncLink(row["id"], org_id, row["backfill_status"], days))
    return found


async def _org_context(conn: Connection, org_id: UUID, user_id: UUID) -> None:
    await set_context(
        conn, org_id=org_id, user_id=user_id, actor_type="system", source="email-sync"
    )


async def _set_backfill(db: Database, account: SyncAccount, link: SyncLink, status: str) -> None:
    async with mail_sync_tx(db, account.user_id) as conn:
        await _org_context(conn, link.organization_id, account.user_id)
        await conn.execute(
            "update mail_account_org_links set backfill_status = %s"
            " where organization_id = %s and id = %s and deleted_at is null",
            (status, link.organization_id, link.link_id),
        )


async def extra_folders(db: Database, account: SyncAccount) -> list[str]:
    """The extra folders the user chose (#83) that still exist."""
    async with mail_sync_tx(db, account.user_id) as conn:
        cur = await conn.execute(
            "select extra_folders from mail_accounts where id = %s and user_id = %s",
            (account.mail_account_id, account.user_id),
        )
        row = await cur.fetchone()
    entries = row["extra_folders"] if row else []
    return [str(e["id"]) for e in entries if isinstance(e, dict) and not e.get("missing")]


async def _folder_gone(db: Database, account: SyncAccount, folder_id: str, cursor_id: UUID) -> None:
    """Mark the folder missing on the mailbox (history: the mail sync) and drop its cursor."""
    async with mail_sync_tx(db, account.user_id) as conn:
        await conn.execute(
            "update mail_accounts set extra_folders = ("
            "  select coalesce(jsonb_agg(case when e ->> 'id' = %s"
            "    then e || '{\"missing\": true}'::jsonb else e end), '[]'::jsonb)"
            "  from jsonb_array_elements(extra_folders) e)"
            " where id = %s and user_id = %s",
            (folder_id, account.mail_account_id, account.user_id),
        )
        await conn.execute(
            "delete from mail_sync_cursors where id = %s and user_id = %s",
            (cursor_id, account.user_id),
        )


async def _set_failing(db: Database, account: SyncAccount, failing: bool) -> None:
    async with mail_sync_tx(db, account.user_id) as conn:
        if failing:
            await conn.execute(
                "update mail_accounts set status_reason = 'sync_failing'"
                " where id = %s and user_id = %s and status = 'active'",
                (account.mail_account_id, account.user_id),
            )
        else:
            await conn.execute(
                "update mail_accounts set status_reason = null where id = %s and user_id = %s"
                " and status = 'active' and status_reason = 'sync_failing'",
                (account.mail_account_id, account.user_id),
            )


class _Run:
    """The state of one mailbox run: token, budget, counters, fetched bodies."""

    def __init__(
        self,
        db: Database,
        settings: Settings,
        provider: MailProvider,
        ingestor: MessageIngestor,
        account: SyncAccount,
        token: str,
        budget_seconds: float,
        monotonic: Callable[[], float],
    ) -> None:
        self.db = db
        self.settings = settings
        self.provider = provider
        self.ingestor = ingestor
        self.account = account
        self.ctx = ProviderContext(str(account.mail_account_id), token)
        self.deadline = monotonic() + budget_seconds
        self.monotonic = monotonic
        self.refreshed = False
        self.pages = 0
        self.messages = 0
        self.failing = False
        self.throttled = False
        self._full: dict[str, ProviderMessage] = {}

    def out_of_time(self) -> bool:
        return self.monotonic() >= self.deadline

    async def fetch_full(self, provider_message_id: str) -> ProviderMessage:
        """Body and headers, at most once per run (several organizations may store it)."""
        if provider_message_id not in self._full:
            self._full[provider_message_id] = await self.provider.get_message(
                self.ctx, provider_message_id, include_body=True, include_headers=True
            )
        return self._full[provider_message_id]

    async def refresh_token(self) -> None:
        """Graph said 401: refresh once; a second 401 means the user must sign in again."""
        if self.refreshed:
            async with mail_sync_tx(self.db, self.account.user_id) as conn:
                await conn.execute(
                    "update mail_accounts set status = 'needs_reauth',"
                    " status_reason = 'unauthorized', auth_failed_at = now()"
                    " where id = %s and user_id = %s and status = 'active'",
                    (self.account.mail_account_id, self.account.user_id),
                )
            raise _StopMailbox("needs_reauth")
        self.refreshed = True
        try:
            token = await tokens.get_valid_access_token(
                self.db,
                self.settings,
                self.provider,
                self.account.user_id,
                self.account.mail_account_id,
                force_refresh=True,
            )
        except tokens.MailReauthRequired:
            raise _StopMailbox("needs_reauth") from None
        self.ctx = ProviderContext(str(self.account.mail_account_id), token)

    async def hand_over(self, links: list[SyncLink], page: MessagePage) -> None:
        self.pages += 1
        self.messages += len(page.messages)
        if page.messages:
            await self.ingestor.ingest(self.account, links, page.messages, self.fetch_full)
        if page.removed_ids:
            await self.ingestor.removed(self.account, page.removed_ids)

    async def call(self, fetch: Callable[[ProviderContext], Awaitable[MessagePage]]) -> MessagePage:
        """A provider call with the 401 handling (one forced refresh, then a new ctx)."""
        while True:
            try:
                return await fetch(self.ctx)
            except GraphError as error:
                if error.status != 401:
                    raise
                await self.refresh_token()

    async def sync_folder(self, folder: str, links: list[SyncLink], since_days: int) -> str:
        """Returns the folder's result: done, partial, throttled, failed, skipped."""
        async with mail_sync_tx(self.db, self.account.user_id) as conn:
            row = await cursors.get_or_create(
                conn, self.account.user_id, self.account.mail_account_id, folder
            )
        if row["throttled_until"] and row["throttled_until"] > clock.now():
            return "skipped"
        url = row["next_link"] or row["delta_link"]
        since = None if url else clock.now() - timedelta(days=since_days)
        resynced = False
        while True:
            if self.out_of_time():
                return "partial"
            try:
                page = await self.call(
                    partial(self.provider.list_messages, folder_id=folder, cursor=url, since=since)
                )
            except (GraphError, UnexpectedCursor) as error:
                status = getattr(error, "status", 0)
                code = getattr(error, "code", "unexpected_cursor")
                resync = (
                    status == 410 or code in RESYNC_CODES or isinstance(error, UnexpectedCursor)
                )
                if status == 404 and folder not in WELL_KNOWN_FOLDERS:
                    # An extra folder deleted in Outlook (#83): stop syncing it, tell the user.
                    await _folder_gone(self.db, self.account, folder, row["id"])
                    logger.info("mail sync folder gone")
                    return "missing"
                if resync and not resynced:
                    resynced = True
                    async with mail_sync_tx(self.db, self.account.user_id) as conn:
                        await cursors.reset(conn, row["id"])
                    url, since = None, clock.now() - timedelta(days=since_days)
                    logger.info("mail sync folder resync", extra={"folder": folder})
                    continue
                async with mail_sync_tx(self.db, self.account.user_id) as conn:
                    if status in (429, 503):
                        wait = getattr(error, "retry_after", None) or DEFAULT_THROTTLE_SECONDS
                        # Graph throttles per mailbox: every folder waits.
                        for other in WELL_KNOWN_FOLDERS:
                            await cursors.get_or_create(
                                conn, self.account.user_id, self.account.mail_account_id, other
                            )
                        await cursors.throttle_mailbox(
                            conn,
                            self.account.user_id,
                            self.account.mail_account_id,
                            clock.now() + timedelta(seconds=wait),
                        )
                        self.throttled = True
                        logger.info(
                            "mail sync throttled", extra={"folder": folder, "seconds": wait}
                        )
                        return "throttled"
                    failures = await cursors.record_failure(conn, row["id"], str(code))
                logger.warning(
                    "mail sync folder failed",
                    extra={"folder": folder, "code": str(code), "failures": failures},
                )
                if failures >= MAX_CONSECUTIVE_FAILURES:
                    self.failing = True
                return "failed"
            await self.hand_over(links, page)
            async with mail_sync_tx(self.db, self.account.user_id) as conn:
                if page.has_more and page.next_cursor:
                    await cursors.save_next_link(conn, row["id"], page.next_cursor)
                else:
                    await cursors.complete(conn, row["id"], page.delta_cursor)
            if not (page.has_more and page.next_cursor):
                return "done"
            url, since = page.next_cursor, None

    async def backfill(self, link: SyncLink) -> bool:
        """A newly linked organization: a plain listing of its window, for it alone."""
        await _set_backfill(self.db, self.account, link, "running")
        since = clock.now() - timedelta(days=link.backfill_days)
        for folder in WELL_KNOWN_FOLDERS:
            cursor: str | None = None
            while True:
                if self.out_of_time():
                    return False
                page = await self.call(
                    partial(
                        self.provider.list_history, folder_id=folder, cursor=cursor, since=since
                    )
                )
                await self.hand_over([link], page)
                if not (page.has_more and page.next_cursor):
                    break
                cursor = page.next_cursor
        await _set_backfill(self.db, self.account, link, "done")
        return True


async def sync_mailbox(
    db: Database,
    settings: Settings,
    provider: MailProvider,
    ingestor: MessageIngestor,
    mail_account_id: UUID,
    user_id: UUID,
    *,
    budget_seconds: float = TIME_BUDGET_SECONDS,
    monotonic: Callable[[], float] = time.monotonic,
) -> SyncOutcome:
    account = SyncAccount(mail_account_id, user_id)
    started = monotonic()
    if not await _acquire_lease(db, account):
        return SyncOutcome("locked")
    outcome = SyncOutcome("unavailable")
    try:
        outcome = await _run(db, settings, provider, ingestor, account, budget_seconds, monotonic)
    finally:
        await _release_lease(db, account, outcome.status in ("synced", "partial", "no_links"))
        logger.info(
            "mail sync run",
            extra={
                "status": outcome.status,
                "pages": outcome.pages,
                "messages": outcome.messages,
                "duration_ms": int((monotonic() - started) * 1000),
            },
        )
    return outcome


async def _run(
    db: Database,
    settings: Settings,
    provider: MailProvider,
    ingestor: MessageIngestor,
    account: SyncAccount,
    budget_seconds: float,
    monotonic: Callable[[], float],
) -> SyncOutcome:
    try:
        token = await tokens.get_valid_access_token(
            db, settings, provider, account.user_id, account.mail_account_id
        )
    except tokens.MailReauthRequired:
        return SyncOutcome("needs_reauth")
    except tokens.MailTokenUnavailable:
        return SyncOutcome("unavailable")
    links = await active_links(db, account)
    if not links:
        return SyncOutcome("no_links")
    run = _Run(db, settings, provider, ingestor, account, token, budget_seconds, monotonic)
    since_days = max(link.backfill_days for link in links)
    async with mail_sync_tx(db, account.user_id) as conn:
        before = {
            row["folder_id"]: row["initial_sync_completed_at"]
            for row in await cursors.list_cursors(conn, account.user_id, account.mail_account_id)
        }
    first_sync = not all(before.get(folder) for folder in WELL_KNOWN_FOLDERS)
    results: dict[str, str] = {}
    try:
        for folder in (*WELL_KNOWN_FOLDERS, *await extra_folders(db, account)):
            results[folder] = await run.sync_folder(folder, links, since_days)
            if run.throttled:
                break
        pending = [link for link in links if link.backfill_status in ("pending", "running")]
        core_done = all(results.get(folder) == "done" for folder in WELL_KNOWN_FOLDERS)
        if pending and core_done:
            for link in pending:
                if first_sync:
                    # The initial sync just covered every link, this one included.
                    await _set_backfill(db, account, link, "done")
                elif not await run.backfill(link):
                    results["backfill"] = "partial"
                    break
    except _StopMailbox:
        return SyncOutcome("needs_reauth", run.pages, run.messages, results)
    await _set_failing(db, account, run.failing)
    complete = all(
        result in ("done", "skipped", "throttled", "missing") for result in results.values()
    )
    return SyncOutcome("synced" if complete else "partial", run.pages, run.messages, results)
