"""mail_sync_cursors (#76): one row per mailbox and folder, user-level (RLS on the
mailbox's owner). Run in `mail_sync_tx(db, user_id)` (or a user's own transaction for
"Synka nu"). Only Graph cursor URLs and counters; never business data.
"""

from datetime import datetime
from typing import Any
from uuid import UUID

from crm.tenant.tx import Connection

_COLUMNS = (
    "id, mail_account_id, folder_id, delta_link, next_link, initial_sync_completed_at,"
    " last_run_at, last_error, consecutive_failures, throttled_until, sync_requested_at"
)


async def get_or_create(
    conn: Connection, user_id: UUID, mail_account_id: UUID, folder_id: str
) -> dict[str, Any]:
    await conn.execute(
        "insert into mail_sync_cursors (mail_account_id, user_id, folder_id)"
        " values (%s, %s, %s) on conflict (mail_account_id, folder_id) do nothing",
        (mail_account_id, user_id, folder_id),
    )
    cur = await conn.execute(
        f"select {_COLUMNS} from mail_sync_cursors"  # noqa: S608 - fixed column list
        " where mail_account_id = %s and user_id = %s and folder_id = %s",
        (mail_account_id, user_id, folder_id),
    )
    row = await cur.fetchone()
    assert row is not None  # noqa: S101 - inserted above
    return dict(row)


async def list_cursors(
    conn: Connection, user_id: UUID, mail_account_id: UUID
) -> list[dict[str, Any]]:
    cur = await conn.execute(
        f"select {_COLUMNS} from mail_sync_cursors"  # noqa: S608 - fixed column list
        " where mail_account_id = %s and user_id = %s order by folder_id",
        (mail_account_id, user_id),
    )
    return [dict(r) for r in await cur.fetchall()]


async def save_next_link(conn: Connection, cursor_id: UUID, next_link: str) -> None:
    await conn.execute(
        "update mail_sync_cursors set next_link = %s, last_run_at = now() where id = %s",
        (next_link, cursor_id),
    )


async def complete(conn: Connection, cursor_id: UUID, delta_link: str | None) -> None:
    """The folder is listed to the end: keep the delta link, clear the page cursor and
    the failure counters."""
    await conn.execute(
        "update mail_sync_cursors set delta_link = %s, next_link = null, last_run_at = now(),"
        " initial_sync_completed_at = coalesce(initial_sync_completed_at, now()),"
        " consecutive_failures = 0, last_error = null, throttled_until = null,"
        " sync_requested_at = null"
        " where id = %s",
        (delta_link, cursor_id),
    )


async def reset(conn: Connection, cursor_id: UUID) -> None:
    """410 / resyncRequired: start the folder's initial sync again (idempotent ingest)."""
    await conn.execute(
        "update mail_sync_cursors set delta_link = null, next_link = null,"
        " initial_sync_completed_at = null where id = %s",
        (cursor_id,),
    )


async def throttle(conn: Connection, cursor_id: UUID, until: datetime) -> None:
    await conn.execute(
        "update mail_sync_cursors set throttled_until = %s, last_run_at = now(),"
        " last_error = 'throttled' where id = %s",
        (until, cursor_id),
    )


async def throttle_mailbox(
    conn: Connection, user_id: UUID, mail_account_id: UUID, until: datetime
) -> None:
    """429/503: Graph throttles the whole mailbox, so every folder waits until `until`."""
    await conn.execute(
        "update mail_sync_cursors set throttled_until = %s, last_run_at = now(),"
        " last_error = 'throttled' where mail_account_id = %s and user_id = %s",
        (until, mail_account_id, user_id),
    )


async def record_failure(conn: Connection, cursor_id: UUID, code: str) -> int:
    """One more consecutive failure; returns the new count."""
    cur = await conn.execute(
        "update mail_sync_cursors set consecutive_failures = consecutive_failures + 1,"
        " last_error = %s, last_run_at = now() where id = %s returning consecutive_failures",
        (code[:100], cursor_id),
    )
    row = await cur.fetchone()
    return int(row["consecutive_failures"]) if row else 0


async def request_sync(
    conn: Connection, user_id: UUID, mail_account_id: UUID, folders: tuple[str, ...]
) -> datetime | None:
    """ "Synka nu": marks the mailbox's folders; returns the previous request time (the
    API refuses a second request within a minute)."""
    previous: datetime | None = None
    for folder in folders:
        row = await get_or_create(conn, user_id, mail_account_id, folder)
        if row["sync_requested_at"] and (previous is None or row["sync_requested_at"] > previous):
            previous = row["sync_requested_at"]
    await conn.execute(
        "update mail_sync_cursors set sync_requested_at = now()"
        " where mail_account_id = %s and user_id = %s",
        (mail_account_id, user_id),
    )
    return previous
