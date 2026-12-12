"""calendar_sync_states (#127): one row per mailbox, user-level (RLS on the mailbox's
owner). Run in `mail_sync_tx(db, user_id)` or the owner's own transaction. The delta and
next links carry Graph's sync state, so they are encrypted with the keyring, bound to the
row and column; `crm secrets-reencrypt` rotates them.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from crm.security.keyring import Keyring, register_encrypted_column
from crm.tenant.tx import Connection

TABLE = "calendar_sync_states"
DELTA = register_encrypted_column(TABLE, "mail_account_id", "delta_link_enc", scope="user")
NEXT = register_encrypted_column(TABLE, "mail_account_id", "next_link_enc", scope="user")


@dataclass(frozen=True)
class SyncState:
    delta_link: str | None
    next_link: str | None
    window_start: datetime | None
    window_end: datetime | None
    status: str
    failure_count: int


async def ensure(conn: Connection, user_id: UUID, mail_account_id: UUID) -> None:
    await conn.execute(
        "insert into calendar_sync_states (mail_account_id, user_id) values (%s, %s)"
        " on conflict (mail_account_id) do nothing",
        (mail_account_id, user_id),
    )


async def acquire(conn: Connection, user_id: UUID, mail_account_id: UUID, minutes: int) -> bool:
    """The mailbox's calendar lease, only if free: two workers never sync it at once."""
    await ensure(conn, user_id, mail_account_id)
    cur = await conn.execute(
        "update calendar_sync_states set locked_until = now() + make_interval(mins => %s)"
        " where mail_account_id = %s and user_id = %s"
        " and (locked_until is null or locked_until < now()) returning mail_account_id",
        (minutes, mail_account_id, user_id),
    )
    return await cur.fetchone() is not None


async def release(conn: Connection, user_id: UUID, mail_account_id: UUID, synced: bool) -> None:
    await conn.execute(
        "update calendar_sync_states set locked_until = null,"
        " last_synced_at = case when %s then now() else last_synced_at end"
        " where mail_account_id = %s and user_id = %s",
        (synced, mail_account_id, user_id),
    )


async def read(
    conn: Connection, keyring: Keyring, user_id: UUID, mail_account_id: UUID
) -> SyncState:
    cur = await conn.execute(
        "select delta_link_enc, next_link_enc, window_start, window_end, status, failure_count"
        " from calendar_sync_states where mail_account_id = %s and user_id = %s",
        (mail_account_id, user_id),
    )
    row: dict[str, Any] | None = await cur.fetchone()
    if row is None:
        return SyncState(None, None, None, None, "pending", 0)
    return SyncState(
        delta_link=(
            keyring.decrypt(row["delta_link_enc"], DELTA.bind(mail_account_id))
            if row["delta_link_enc"]
            else None
        ),
        next_link=(
            keyring.decrypt(row["next_link_enc"], NEXT.bind(mail_account_id))
            if row["next_link_enc"]
            else None
        ),
        window_start=row["window_start"],
        window_end=row["window_end"],
        status=row["status"],
        failure_count=int(row["failure_count"]),
    )


async def start_window(
    conn: Connection, user_id: UUID, mail_account_id: UUID, start: datetime, end: datetime
) -> None:
    """A new initial sync of [start, end): the links are dropped."""
    await conn.execute(
        "update calendar_sync_states set delta_link_enc = null, next_link_enc = null,"
        " window_start = %s, window_end = %s where mail_account_id = %s and user_id = %s",
        (start, end, mail_account_id, user_id),
    )


async def save_next(
    conn: Connection, keyring: Keyring, user_id: UUID, mail_account_id: UUID, link: str
) -> None:
    await conn.execute(
        "update calendar_sync_states set next_link_enc = %s, status = 'partial'"
        " where mail_account_id = %s and user_id = %s",
        (keyring.encrypt(link, NEXT.bind(mail_account_id)), mail_account_id, user_id),
    )


async def complete(
    conn: Connection, keyring: Keyring, user_id: UUID, mail_account_id: UUID, delta: str | None
) -> None:
    await conn.execute(
        "update calendar_sync_states set delta_link_enc = %s, next_link_enc = null,"
        " status = 'synced', failure_count = 0, last_error = null, retry_after = null"
        " where mail_account_id = %s and user_id = %s",
        (
            keyring.encrypt(delta, DELTA.bind(mail_account_id)) if delta else None,
            mail_account_id,
            user_id,
        ),
    )


async def throttle(conn: Connection, user_id: UUID, mail_account_id: UUID, until: datetime) -> None:
    await conn.execute(
        "update calendar_sync_states set retry_after = %s, last_error = 'throttled'"
        " where mail_account_id = %s and user_id = %s",
        (until, mail_account_id, user_id),
    )


async def set_status(
    conn: Connection, user_id: UUID, mail_account_id: UUID, status: str, error: str | None
) -> None:
    await conn.execute(
        "update calendar_sync_states set status = %s, last_error = %s"
        " where mail_account_id = %s and user_id = %s",
        (status, error[:100] if error else None, mail_account_id, user_id),
    )


async def record_failure(
    conn: Connection, user_id: UUID, mail_account_id: UUID, code: str, failing_after: int
) -> int:
    cur = await conn.execute(
        "update calendar_sync_states set failure_count = failure_count + 1, last_error = %s,"
        " status = case when failure_count + 1 >= %s then 'failing' else status end"
        " where mail_account_id = %s and user_id = %s returning failure_count",
        (code[:100], failing_after, mail_account_id, user_id),
    )
    row = await cur.fetchone()
    return int(row["failure_count"]) if row else 0


async def reset(conn: Connection, user_id: UUID, mail_account_id: UUID) -> None:
    """Start over on the next run ("Dela ämnet" again, a reconnect): the row goes."""
    await conn.execute(
        "delete from calendar_sync_states where mail_account_id = %s and user_id = %s",
        (mail_account_id, user_id),
    )
