"""The Gmail metadata sync (#125): sent and reply detection for a Gmail or Google Workspace
mailbox, every 5 minutes (`gmail_sync_tick`) and on "Synka nu".

    outcome = await sync_mailbox(db, settings, mail_account_id, user_id)

1. **Lease**: `mail_accounts.sync_locked_until` (as for Graph, #76), so two workers never
   sync one mailbox at once. A mailbox still backing off (`gmail_sync_states.retry_after`)
   waits.
2. **Token** from `get_valid_access_token` (#70) with the Gmail refresher: one refresh at a
   time under the credentials row lock. `invalid_grant` makes the mailbox `needs_reauth`
   ("Gmail-anslutningen har gått ut - Återanslut") and the state `auth_failed`. A Gmail
   401 refreshes once and tries again.
3. **First sync, and a resync**: the mailbox's historyId from `getProfile` first (so
   nothing that arrives meanwhile is missed), then the SENT and the INBOX label newest
   first, page by page, each message's metadata (`format=metadata`, the header fields of
   crm.mail.google.client.METADATA_HEADERS), stopping at the first page that reaches past
   30 days (`internalDate`; `q` is not allowed with the metadata scope). At most
   `FULL_LIMIT` messages per label.
4. **Incremental**: `history.list` from the stored historyId (messages added to, or
   labelled, SENT or INBOX), then their metadata. A 404 means Gmail no longer has that
   history: the state becomes `resyncing` and the last 30 days are read again. Message
   ids are `gmail:<id>`, so nothing is stored twice.
5. The messages go through the **same pipeline as Microsoft Graph and IMAP**: the
   ingestor (#77) matches participants per linked organization (exclusions #78, the
   GDPR suppression list) and stores metadata in the shared message tables, once per
   organization; send detection (#81) and reply detection (#82) run as post-ingest
   hooks. Outreach is recorded with source `gmail`, history with the actor "Gmail-synk".
6. **Failures** (429, 5xx, network) back off: 5, 10, 20 … minutes, at least what
   Retry-After asks, at most 6 hours. After five in a row the mailbox shows
   "Synkningen misslyckas". The status block says when the next try is.

Bodies are never read: the scope cannot, and the sync never asks. Logs carry counts,
durations and error codes only: never addresses, subjects or ids. Never sends (R1).
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import partial
from typing import Any, TypeVar
from uuid import UUID

import httpx

from crm.core import clock
from crm.core.config import Settings
from crm.core.db import Database
from crm.mail.google import oauth
from crm.mail.google.client import GmailClient, GmailError, http_client
from crm.mail.google.messages import internal_date, to_provider_message
from crm.mail.ingest.ingestor import MailMessageIngestor
from crm.mail.provider import ProviderMessage, ProviderTokenSet
from crm.mail.repo.accounts import mail_sync_tx
from crm.mail.sync.engine import active_links
from crm.mail.sync.ingest_port import SyncAccount, SyncLink
from crm.mail.tokens import MailReauthRequired, MailTokenUnavailable, get_valid_access_token
from crm.tenant.tx import Source

logger = logging.getLogger("crm.mail.google.sync")

SOURCE: Source = "gmail_sync"
LABELS = ("SENT", "INBOX")
WINDOW_DAYS = 30
FULL_LIMIT = 1000
INCREMENTAL_LIMIT = 2000
FETCH_PARALLEL = 5
INGEST_CHUNK = 100
LEASE = timedelta(minutes=5)
FAILING_AFTER = 5
MAX_BACKOFF = timedelta(hours=6)

T = TypeVar("T")


def backoff(failures: int, retry_after: float | None = None) -> timedelta:
    """5, 10, 20, ... minutes, at least what Google asked for, at most six hours."""
    step = timedelta(minutes=5 * 2 ** min(max(failures - 1, 0), 8))
    asked = timedelta(seconds=retry_after or 0)
    return min(max(step, asked), MAX_BACKOFF)


class GmailTokens:
    """The refresher crm.mail.tokens calls for a Gmail mailbox."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    async def refresh(self, refresh_token: str) -> ProviderTokenSet:
        return await oauth.refresh(self._settings, refresh_token)


@dataclass
class SyncOutcome:
    status: str
    messages: int = 0
    mode: str | None = None


async def _state(db: Database, account: SyncAccount) -> dict[str, Any] | None:
    async with mail_sync_tx(db, account.user_id, SOURCE) as conn:
        cur = await conn.execute(
            "select history_id, status, failure_count, retry_after from gmail_sync_states"
            " where mail_account_id = %s and user_id = %s",
            (account.mail_account_id, account.user_id),
        )
        return await cur.fetchone()


async def _acquire_lease(db: Database, account: SyncAccount) -> bool:
    async with mail_sync_tx(db, account.user_id, SOURCE) as conn:
        cur = await conn.execute(
            "update mail_accounts set sync_locked_until = now() + %s"
            " where id = %s and user_id = %s and provider = 'google' and status = 'active'"
            " and deleted_at is null"
            " and (sync_locked_until is null or sync_locked_until < now()) returning id",
            (LEASE, account.mail_account_id, account.user_id),
        )
        return await cur.fetchone() is not None


async def _release_lease(db: Database, account: SyncAccount, synced_at: datetime | None) -> None:
    async with mail_sync_tx(db, account.user_id, SOURCE) as conn:
        await conn.execute(
            "update mail_accounts set sync_locked_until = null,"
            " last_synced_at = coalesce(%s, last_synced_at),"
            " status_reason = case when %s and status_reason = 'sync_failing' then null"
            " else status_reason end"
            " where id = %s and user_id = %s",
            (synced_at, synced_at is not None, account.mail_account_id, account.user_id),
        )


_UPSERT_OK = """
insert into gmail_sync_states (mail_account_id, user_id, history_id, status, failure_count,
    retry_after, last_error, last_polled_at, last_success_at, last_full_sync_at)
values (%(account)s, %(user)s, %(history)s, 'ok', 0, null, null, %(now)s, %(now)s, %(full)s)
on conflict (mail_account_id) do update set
    history_id = excluded.history_id, status = 'ok', failure_count = 0, retry_after = null,
    last_error = null, last_polled_at = excluded.last_polled_at,
    last_success_at = excluded.last_success_at,
    last_full_sync_at = coalesce(excluded.last_full_sync_at, gmail_sync_states.last_full_sync_at)
"""
_UPSERT_FAILED = """
insert into gmail_sync_states (mail_account_id, user_id, status, failure_count, retry_after,
    last_error, last_polled_at)
values (%(account)s, %(user)s, %(status)s, %(failures)s, %(retry)s, %(code)s, %(now)s)
on conflict (mail_account_id) do update set
    status = case when gmail_sync_states.status = 'resyncing' and %(status)s = 'failed'
        then 'resyncing' else %(status)s end,
    failure_count = %(failures)s, retry_after = %(retry)s, last_error = %(code)s,
    last_polled_at = %(now)s
"""


async def _account_live(conn: Any, account: SyncAccount) -> bool:
    cur = await conn.execute(
        "select 1 from mail_accounts where id = %s and user_id = %s and deleted_at is null",
        (account.mail_account_id, account.user_id),
    )
    return await cur.fetchone() is not None


async def _record_success(
    db: Database, account: SyncAccount, history_id: str, full: bool, now: datetime
) -> None:
    async with mail_sync_tx(db, account.user_id, SOURCE) as conn:
        if not await _account_live(conn, account):  # disconnected while syncing
            return
        await conn.execute(
            _UPSERT_OK,
            {
                "account": account.mail_account_id,
                "user": account.user_id,
                "history": history_id,
                "now": now,
                "full": now if full else None,
            },
        )


async def _record_failure(
    db: Database,
    account: SyncAccount,
    state: dict[str, Any] | None,
    code: str,
    now: datetime,
    *,
    retry_after: float | None = None,
    status: str = "failed",
) -> None:
    failures = int((state or {}).get("failure_count") or 0) + 1
    async with mail_sync_tx(db, account.user_id, SOURCE) as conn:
        if not await _account_live(conn, account):
            return
        await conn.execute(
            _UPSERT_FAILED,
            {
                "account": account.mail_account_id,
                "user": account.user_id,
                "status": status,
                "failures": failures,
                "retry": None if status == "auth_failed" else now + backoff(failures, retry_after),
                "code": code[:100],
                "now": now,
            },
        )
        if failures >= FAILING_AFTER and status == "failed":
            await conn.execute(
                "update mail_accounts set status_reason = 'sync_failing'"
                " where id = %s and user_id = %s and status = 'active'",
                (account.mail_account_id, account.user_id),
            )
    logger.warning("gmail sync failed", extra={"code": code, "failures": failures})


async def _mark_resyncing(db: Database, account: SyncAccount) -> None:
    async with mail_sync_tx(db, account.user_id, SOURCE) as conn:
        await conn.execute(
            "update gmail_sync_states set status = 'resyncing', last_error = 'history_expired'"
            " where mail_account_id = %s and user_id = %s",
            (account.mail_account_id, account.user_id),
        )


class _Run:
    """One sync run of one mailbox: the client, the links, a token refresh at most once."""

    def __init__(
        self,
        db: Database,
        settings: Settings,
        account: SyncAccount,
        links: list[SyncLink],
        client: GmailClient,
        now: datetime,
    ) -> None:
        self.db = db
        self.settings = settings
        self.account = account
        self.links = links
        self.client = client
        self.now = now
        self.ingestor = MailMessageIngestor(db)
        self._refresh_lock = asyncio.Lock()
        self._refreshed = False
        self.stored = 0

    async def call(self, fn: Callable[[], Awaitable[T]]) -> T:
        """A Gmail call; a 401 refreshes the token once per run and tries again."""
        used = self.client.access_token
        try:
            return await fn()
        except GmailError as error:
            if error.code != "unauthorized":
                raise
        async with self._refresh_lock:
            if self.client.access_token == used:
                if self._refreshed:
                    raise GmailError("unauthorized")
                self._refreshed = True
                self.client.access_token = await get_valid_access_token(
                    self.db,
                    self.settings,
                    GmailTokens(self.settings),
                    self.account.user_id,
                    self.account.mail_account_id,
                    force_refresh=True,
                    source=SOURCE,
                )
        return await fn()

    async def fetch(self, ids: list[str]) -> list[dict[str, Any]]:
        """The metadata of these messages; one deleted meanwhile is left out."""
        found: dict[int, dict[str, Any]] = {}
        gate = asyncio.Semaphore(FETCH_PARALLEL)

        async def one(index: int, message_id: str) -> None:
            async with gate:
                try:
                    found[index] = await self.call(lambda: self.client.get_metadata(message_id))
                except GmailError as error:
                    if error.code != "not_found":
                        raise

        # gather, not a TaskGroup: the first GmailError itself reaches the caller (a
        # TaskGroup would wrap it in an ExceptionGroup); the other fetches are cancelled.
        tasks = [asyncio.create_task(one(i, message_id)) for i, message_id in enumerate(ids)]
        try:
            await asyncio.gather(*tasks)
        except BaseException:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            raise
        return [found[i] for i in sorted(found)]

    async def ingest(self, raws: list[dict[str, Any]], cutoff: datetime | None = None) -> int:
        messages: list[ProviderMessage] = []
        for raw in raws:
            if cutoff is not None and (internal_date(raw) or self.now) < cutoff:
                continue
            try:
                message = to_provider_message(raw)
            except Exception:  # one unreadable header block never stops the run
                logger.warning("gmail message headers unreadable")
                continue
            if message is not None:
                messages.append(message)
        if not messages:
            return 0
        by_id = {m.provider_message_id: m for m in messages}

        async def fetch_full(provider_message_id: str) -> ProviderMessage:
            # The metadata is all there is: the scope cannot read a body (#125).
            return by_id[provider_message_id]

        result = await self.ingestor.ingest(self.account, self.links, messages, fetch_full)
        self.stored += result.stored
        return len(messages)

    async def full(self) -> tuple[int, str]:
        """The last 30 days of SENT and INBOX; returns (messages, the history id to keep)."""
        profile = await self.call(self.client.profile)
        cutoff = self.now - timedelta(days=WINDOW_DAYS)
        total = 0
        for label in LABELS:
            page: str | None = None
            seen = 0
            while True:
                ids, page = await self.call(partial(self.client.list_message_ids, label, page))
                raws = await self.fetch(ids)
                total += await self.ingest(raws, cutoff)
                seen += len(ids)
                older = any((internal_date(raw) or self.now) < cutoff for raw in raws)
                if older or page is None or seen >= FULL_LIMIT:
                    break
        return total, profile.history_id

    async def incremental(self, start: str) -> tuple[int, str]:
        """What arrived since `start`; returns (messages, the history id to keep)."""
        ids: dict[str, None] = {}
        page: str | None = None
        latest = start
        resume_at: str | None = None
        while True:
            found = await self.call(partial(self.client.history, start, page))
            ids.update(dict.fromkeys(found.message_ids))
            latest = found.history_id or latest
            page = found.next_page_token
            if page is None:
                break
            if len(ids) >= INCREMENTAL_LIMIT and found.last_record_id:
                resume_at = found.last_record_id  # the next run goes on from here
                break
        total = 0
        listed = list(ids)
        for at in range(0, len(listed), INGEST_CHUNK):
            total += await self.ingest(await self.fetch(listed[at : at + INGEST_CHUNK]))
        return total, resume_at or latest


async def _sync(
    db: Database, settings: Settings, account: SyncAccount, now: datetime
) -> SyncOutcome:
    state = await _state(db, account)
    if state is not None and state["retry_after"] is not None and state["retry_after"] > now:
        return SyncOutcome("backoff")
    links = await active_links(db, account)
    if not links:
        return SyncOutcome("no_links")
    try:
        token = await get_valid_access_token(
            db,
            settings,
            GmailTokens(settings),
            account.user_id,
            account.mail_account_id,
            source=SOURCE,
        )
    except MailReauthRequired as reauth:
        await _record_failure(db, account, state, reauth.reason, now, status="auth_failed")
        return SyncOutcome("needs_reauth")
    except MailTokenUnavailable:
        await _record_failure(db, account, state, "token_unavailable", now)
        return SyncOutcome("failed")

    try:
        async with http_client() as http:
            run = _Run(db, settings, account, links, GmailClient(http, token), now)
            history = state["history_id"] if state else None
            if history is None or state is None or state["status"] in ("pending", "resyncing"):
                count, keep = await run.full()
                mode = "resync" if state and state["status"] == "resyncing" else "full"
            else:
                try:
                    count, keep = await run.incremental(str(history))
                    mode = "incremental"
                except GmailError as error:
                    if error.code != "history_expired":
                        raise
                    await _mark_resyncing(db, account)
                    count, keep = await run.full()
                    mode = "resync"
    except MailReauthRequired as reauth:
        await _record_failure(db, account, state, reauth.reason, now, status="auth_failed")
        return SyncOutcome("needs_reauth")
    except MailTokenUnavailable:
        await _record_failure(db, account, state, "token_unavailable", now)
        return SyncOutcome("failed")
    except GmailError as error:
        await _record_failure(db, account, state, error.code, now, retry_after=error.retry_after)
        return SyncOutcome("failed")
    except httpx.HTTPError:
        await _record_failure(db, account, state, "unavailable", now)
        return SyncOutcome("failed")
    await _record_success(db, account, keep, mode != "incremental", now)
    return SyncOutcome("synced", count, mode)


async def sync_mailbox(
    db: Database, settings: Settings, mail_account_id: UUID, user_id: UUID
) -> SyncOutcome:
    """One sync of one Gmail mailbox (see the module docstring)."""
    started = clock.now()
    account = SyncAccount(mail_account_id, user_id, provider="google")
    outcome = SyncOutcome("locked")
    if not await _acquire_lease(db, account):
        logger.info("gmail sync", extra={"status": outcome.status})
        return outcome
    try:
        outcome = await _sync(db, settings, account, started)
        return outcome
    finally:
        await _release_lease(db, account, started if outcome.status == "synced" else None)
        logger.info(
            "gmail sync",
            extra={
                "status": outcome.status,
                "mode": outcome.mode,
                "messages": outcome.messages,
                "duration_ms": int((clock.now() - started).total_seconds() * 1000),
            },
        )
