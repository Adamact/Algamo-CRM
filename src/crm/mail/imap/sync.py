"""The IMAP poll (#126): sent and reply detection for an IMAP mailbox, every 10 minutes
(`imap_sync_tick`) and on "Synka nu".

    outcome = await poll_mailbox(db, settings, redis, mail_account_id, user_id)

1. **One connection per account**: the mailbox's Redis lock (crm.mail.imap.lock), shared
   with drafts and the password test. Providers limit connections; two workers never
   poll one mailbox at once, and a draft waits for the poll. A mailbox that is busy is
   skipped (`locked`); the next tick polls it.
2. **Connect → act → log out** in a worker thread (`asyncio.to_thread`), socket timeouts
   of 30 s and at most `POLL_SESSION_SECONDS` for the whole session. For the inbox and
   the Sent folder (SPECIAL-USE `\\Sent`, else "Sent", "Skickat", "Skickade objekt",
   "INBOX.Sent"): EXAMINE (read-only), compare UIDVALIDITY
   with `imap_sync_states`, search the new UIDs and fetch **header fields only** (who,
   when, Message-ID, In-Reply-To, References, Auto-Submitted, ...). Bodies are never
   fetched or stored.
3. **A UIDVALIDITY change** (or the first poll): the last 30 days of the folder are read
   again. Message ids are `imap:<folder>:<Message-ID>`, so a message seen before is the
   same row: no duplicates.
4. The messages go through the **same pipeline as Microsoft Graph**: the ingestor (#77)
   matches participants per linked organization and stores metadata in the shared
   message tables; send detection (#81: Message-ID, `X-Algamo-CRM-Draft-Id`, or the same
   recipient and normalised subject within 7 days for clients that re-create the message
   on send) and reply detection (#82: In-Reply-To/References through the thread root, or
   any message from the contact after the send; `Auto-Submitted` is an auto-reply, never
   a reply) run as post-ingest hooks. Outreach is recorded with source `imap`, history
   with the actor "IMAP-synk".
5. **Failures** back off per folder (`retry_after`, `failure_count`). The mailbox counts
   as synced ("Senast synkad", no "Synkningen misslyckas") only when no folder is failing,
   a folder skipped this time because it is backing off included. A refused password
   sets `needs_reauth` with `auth_failed_at` ("IMAP-inloggningen misslyckades - uppdatera
   lösenordet").

Logs carry counts and error codes only: never addresses, subjects or bodies.
"""

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any
from uuid import UUID

from crm.core import clock
from crm.core.config import Settings
from crm.core.db import Database
from crm.core.errors import ApiError
from crm.mail.imap import client, repo
from crm.mail.imap.client import FetchedHeaders, ImapAccount, ImapError, ImapSession
from crm.mail.imap.folders import by_name, pick_sent
from crm.mail.imap.lock import MailboxBusy, mailbox_lock
from crm.mail.imap.messages import to_provider_message
from crm.mail.imap.service import load_mailbox, mark_auth_failed
from crm.mail.ingest.ingestor import MailMessageIngestor
from crm.mail.provider import ProviderMessage
from crm.mail.repo import accounts
from crm.mail.repo.accounts import mail_sync_tx
from crm.mail.sync.engine import active_links
from crm.mail.sync.ingest_port import SyncAccount
from crm.security.keyring import KeyringError, keyring_from_settings
from crm.tenant.tx import Connection

logger = logging.getLogger("crm.mail.imap.sync")

SOURCE = "imap_sync"
FOLDERS = ("inbox", "sentitems")
WINDOW_DAYS = 30
BATCH_LIMIT = 500
FAILING_AFTER = 5
MAX_BACKOFF = timedelta(hours=6)


def backoff(failures: int) -> timedelta:
    """5, 10, 20, ... minutes, at most six hours."""
    return min(timedelta(minutes=5 * 2 ** min(max(failures - 1, 0), 8)), MAX_BACKOFF)


@dataclass
class FolderRead:
    folder: str
    uid_validity: int | None = None
    fetched: list[FetchedHeaders] = field(default_factory=list)
    # The UID to remember: the highest read, or the folder's top on an empty first read.
    last_uid: int = 0
    rescanned: bool = False
    more: bool = False
    error: str | None = None


@dataclass
class PollRead:
    sent_folder: str | None
    folders: dict[str, FolderRead]


@dataclass
class PollOutcome:
    status: str
    messages: int = 0
    folders: dict[str, str] = field(default_factory=dict)


def _read_folder(
    session: ImapSession,
    folder: str,
    raw_name: str,
    state: dict[str, Any] | None,
    today: date,
) -> FolderRead:
    status = session.examine(raw_name)
    known = state is not None and state["uid_validity"] is not None
    rescan = known and status.uid_validity != state["uid_validity"]  # type: ignore[index]
    if not known or rescan:
        uids = session.uids_since(today - timedelta(days=WINDOW_DAYS))
    else:
        uids = session.uids_after(int(state["last_uid"]))  # type: ignore[index]
    batch = uids[:BATCH_LIMIT]
    if batch:
        last_uid = batch[-1]
    elif not known or rescan:
        # Nothing in the window: start after the folder's newest message.
        last_uid = (status.uid_next - 1) if status.uid_next else max(session.search("ALL") or [0])
    else:
        last_uid = int(state["last_uid"])  # type: ignore[index]
    return FolderRead(
        folder=folder,
        uid_validity=status.uid_validity,
        fetched=session.fetch_headers(batch) if batch else [],
        last_uid=last_uid,
        rescanned=bool(rescan),
        more=len(uids) > len(batch),
    )


def read_mailbox(
    settings: Settings,
    login: ImapAccount,
    addresses: tuple[str, ...],
    sent_folder: str | None,
    due: list[str],
    states: dict[str, dict[str, Any]],
    today: date,
) -> PollRead:
    """The whole IMAP session (runs in a worker thread)."""
    with client.open_session(
        login, addresses, settings, budget=client.POLL_SESSION_SECONDS
    ) as session:
        folders = session.list_folders()
        sent = (by_name(folders, sent_folder) if sent_folder else None) or pick_sent(folders)
        raw = {"inbox": "INBOX", "sentitems": sent.raw if sent else None}
        found: dict[str, FolderRead] = {}
        for folder in due:
            name = raw[folder]
            if name is None:
                found[folder] = FolderRead(folder, error="folder_missing")
                continue
            try:
                found[folder] = _read_folder(session, folder, name, states.get(folder), today)
            except ImapError as error:
                if error.code != "folder_missing":
                    raise
                found[folder] = FolderRead(folder, error="folder_missing")
        return PollRead(sent.name if sent else None, found)


async def _states(conn: Connection, user_id: UUID, account_id: UUID) -> dict[str, dict[str, Any]]:
    return {row["folder"]: row for row in await repo.sync_states(conn, user_id, account_id)}


_UPSERT_OK = """
insert into imap_sync_states (mail_account_id, user_id, folder, uid_validity, last_uid,
    status, failure_count, retry_after, last_error, last_polled_at, last_success_at)
values (%(account)s, %(user)s, %(folder)s, %(validity)s, %(last_uid)s, 'ok', 0, null, null,
    %(now)s, %(now)s)
on conflict (mail_account_id, folder) do update set
    uid_validity = excluded.uid_validity, last_uid = excluded.last_uid, status = 'ok',
    failure_count = 0, retry_after = null, last_error = null,
    last_polled_at = excluded.last_polled_at, last_success_at = excluded.last_success_at
"""
_UPSERT_FAILED = """
insert into imap_sync_states (mail_account_id, user_id, folder, status, failure_count,
    retry_after, last_error, last_polled_at)
values (%(account)s, %(user)s, %(folder)s, 'failing', 1, %(retry)s, %(code)s, %(now)s)
on conflict (mail_account_id, folder) do update set
    status = 'failing', failure_count = imap_sync_states.failure_count + 1,
    retry_after = %(retry)s, last_error = %(code)s, last_polled_at = %(now)s
returning failure_count
"""


async def _record_failure(
    db: Database, account: SyncAccount, folders: list[str], code: str, now: datetime
) -> None:
    async with mail_sync_tx(db, account.user_id, SOURCE) as conn:
        worst = 0
        for folder in folders:
            states = await _states(conn, account.user_id, account.mail_account_id)
            failures = int((states.get(folder) or {}).get("failure_count") or 0) + 1
            cur = await conn.execute(
                _UPSERT_FAILED,
                {
                    "account": account.mail_account_id,
                    "user": account.user_id,
                    "folder": folder,
                    "retry": now + backoff(failures),
                    "code": code[:100],
                    "now": now,
                },
            )
            row = await cur.fetchone()
            worst = max(worst, int(row["failure_count"]) if row else failures)
        if worst >= FAILING_AFTER:
            await conn.execute(
                "update mail_accounts set status_reason = 'sync_failing'"
                " where id = %s and user_id = %s and status = 'active'",
                (account.mail_account_id, account.user_id),
            )
    logger.warning("imap poll failed", extra={"code": code, "folders": len(folders)})


async def _ingest(db: Database, account: SyncAccount, links: list[Any], read: FolderRead) -> int:
    messages: list[ProviderMessage] = []
    for fetched in read.fetched:
        try:
            messages.append(to_provider_message(read.folder, read.uid_validity, fetched))
        except Exception:  # one unreadable header block never stops the folder
            logger.warning("imap message headers unreadable", extra={"folder": read.folder})
    if not messages:
        return 0
    by_id = {m.provider_message_id: m for m in messages}

    async def fetch_full(provider_message_id: str) -> ProviderMessage:
        # The headers are all there is: bodies are never fetched (#126).
        return by_id[provider_message_id]

    result = await MailMessageIngestor(db).ingest(account, links, messages, fetch_full)
    return result.stored


async def _poll(
    db: Database, settings: Settings, mail_account_id: UUID, user_id: UUID
) -> PollOutcome:
    account = SyncAccount(mail_account_id, user_id, provider="imap")
    try:
        keyring = keyring_from_settings(settings)
    except KeyringError:
        logger.error("imap password cannot be decrypted: check TOKEN_ENCRYPTION_KEYS")
        return PollOutcome("unavailable")
    async with mail_sync_tx(db, user_id, SOURCE) as conn:
        row = await repo.get_by_id(conn, user_id, mail_account_id)
        if row is None or row["status"] != "active":
            return PollOutcome("inactive")
        try:
            row, mailbox = await load_mailbox(conn, keyring, user_id, mail_account_id)
        except ApiError:
            await accounts.set_status(
                conn, user_id, mail_account_id, "needs_reauth", "credentials_missing"
            )
            return PollOutcome("needs_reauth")
        except KeyringError:
            logger.error("imap password cannot be decrypted: check TOKEN_ENCRYPTION_KEYS")
            return PollOutcome("unavailable")
        states = await _states(conn, user_id, mail_account_id)
    links = await active_links(db, account)
    if not links:
        return PollOutcome("no_links")
    now = clock.now()
    due = [
        f
        for f in FOLDERS
        if not ((states.get(f) or {}).get("retry_after") and states[f]["retry_after"] > now)
    ]
    if not due:
        return PollOutcome("backoff")
    try:
        addresses = await client.resolve(mailbox.login.host, mailbox.login.port, settings)
        read = await asyncio.to_thread(
            read_mailbox,
            settings,
            mailbox.login,
            addresses,
            row["imap_sent_folder"],
            due,
            states,
            now.date(),
        )
    except ImapError as error:
        if error.code == "auth_failed":
            async with mail_sync_tx(db, user_id, SOURCE) as conn:
                await mark_auth_failed(conn, user_id, mail_account_id)
            logger.info("imap sign-in refused", extra={"reason": "auth_failed"})
            return PollOutcome("needs_reauth")
        await _record_failure(db, account, due, error.code, now)
        return PollOutcome("failed")

    outcome = PollOutcome("synced")
    for folder, folder_read in read.folders.items():
        if folder_read.error is not None:
            await _record_failure(db, account, [folder], folder_read.error, now)
            outcome.folders[folder] = folder_read.error
            outcome.status = "partial"
            continue
        outcome.messages += len(folder_read.fetched)
        await _ingest(db, account, links, folder_read)
        async with mail_sync_tx(db, user_id, SOURCE) as conn:
            await conn.execute(
                _UPSERT_OK,
                {
                    "account": mail_account_id,
                    "user": user_id,
                    "folder": folder,
                    "validity": folder_read.uid_validity,
                    "last_uid": folder_read.last_uid,
                    "now": now,
                },
            )
        outcome.folders[folder] = "rescanned" if folder_read.rescanned else "done"
        if folder_read.more:
            outcome.status = "partial"
    # Every folder answered (more may follow next time): the poll works. A folder left
    # out because it is still backing off is still failing. Until the first such poll the
    # UI asks "Har du skickat mejlet?" (#88).
    skipped = [f for f in FOLDERS if f not in due]
    healthy = all(r.error is None for r in read.folders.values()) and not any(
        (states.get(f) or {}).get("status") == "failing" for f in skipped
    )
    async with mail_sync_tx(db, user_id, SOURCE) as conn:
        await conn.execute(
            "update mail_accounts set imap_sent_folder = coalesce(%s, imap_sent_folder),"
            " last_synced_at = case when %s then %s else last_synced_at end,"
            " status_reason = case when %s and status_reason = 'sync_failing' then null"
            " else status_reason end"
            " where id = %s and user_id = %s",
            (
                read.sent_folder,
                healthy,
                now,
                healthy,
                mail_account_id,
                user_id,
            ),
        )
    return outcome


async def poll_mailbox(
    db: Database, settings: Settings, redis: Any, mail_account_id: UUID, user_id: UUID
) -> PollOutcome:
    """One poll of one IMAP mailbox, under its Redis lock (see the module docstring)."""
    started = clock.now()
    outcome = PollOutcome("unavailable")
    try:
        async with mailbox_lock(redis, mail_account_id):
            outcome = await _poll(db, settings, mail_account_id, user_id)
            return outcome
    except MailboxBusy:
        outcome = PollOutcome("locked")
        return outcome
    finally:
        logger.info(
            "imap poll",
            extra={
                "status": outcome.status,
                "messages": outcome.messages,
                "duration_ms": int((clock.now() - started).total_seconds() * 1000),
            },
        )
