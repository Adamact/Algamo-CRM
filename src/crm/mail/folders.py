"""Extra Outlook folders to sync (#83).

Outlook rules often move replies straight into folders such as **Kunder**; the sync (#76)
reads Inbox and Sent Items only, unless the user picks extra folders. The selection is a
property of the mailbox (`mail_accounts.extra_folders`; history in every linked
organization), and each selected folder gets a `mail_sync_cursors` row the engine syncs
like the others. Inbox and Sent Items are always on; Deleted Items and Junk Email are never
offered; at most 10 extra folders. A folder deleted in Outlook is marked missing by the
engine and shown as **Mappen {namn} finns inte längre och synkas inte**.

The tree is always read live from the provider with the user's own token; never cached.
"""

from typing import Any
from uuid import UUID

from psycopg.types.json import Jsonb

from crm.core.errors import ApiError
from crm.mail.provider import WELL_KNOWN_FOLDERS, MailFolder
from crm.mail.sync import cursors_repo as cursors
from crm.tenant.tx import Connection

MAX_EXTRA_FOLDERS = 10
HIDDEN = frozenset({"deleteditems", "junkemail"})


def visible(folders: list[MailFolder]) -> list[MailFolder]:
    """The folders the user may see: everything but Deleted Items and Junk Email (and
    whatever lives below them)."""
    hidden_ids = {f.id for f in folders if f.well_known in HIDDEN}
    shown: list[MailFolder] = []
    for folder in folders:
        if folder.id in hidden_ids or (folder.parent_id and folder.parent_id in hidden_ids):
            hidden_ids.add(folder.id)
            continue
        shown.append(folder)
    return shown


async def current_selection(
    conn: Connection, user_id: UUID, mail_account_id: UUID
) -> list[dict[str, Any]]:
    cur = await conn.execute(
        "select extra_folders from mail_accounts where id = %s and user_id = %s",
        (mail_account_id, user_id),
    )
    row = await cur.fetchone()
    return [e for e in (row["extra_folders"] if row else []) if isinstance(e, dict)]


def tree(folders: list[MailFolder], selection: list[dict[str, Any]]) -> dict[str, Any]:
    chosen = {str(e["id"]) for e in selection if not e.get("missing")}
    return {
        "folders": [
            {
                "id": f.id,
                "name": f.name,
                "parent_id": f.parent_id,
                "well_known": f.well_known,
                # Inbox and Sent Items are always synced and cannot be unchecked.
                "locked": f.well_known in WELL_KNOWN_FOLDERS,
                "selected": f.well_known in WELL_KNOWN_FOLDERS or f.id in chosen,
            }
            for f in visible(folders)
        ],
        "missing": [str(e.get("name") or "") for e in selection if e.get("missing")],
        "max_extra": MAX_EXTRA_FOLDERS,
    }


async def save_selection(
    conn: Connection,
    user_id: UUID,
    mail_account_id: UUID,
    folders: list[MailFolder],
    folder_ids: list[str],
) -> list[dict[str, Any]]:
    """Replace the extra folders of the caller's own mailbox. Ids must be folders of the
    live tree; well-known ones are ignored (always on) and hidden ones refused."""
    offered = {f.id: f for f in visible(folders)}
    extra: list[dict[str, Any]] = []
    for folder_id in dict.fromkeys(folder_ids):
        folder = offered.get(folder_id)
        if folder is None:
            raise ApiError(422, "unknown_folder")
        if folder.well_known in WELL_KNOWN_FOLDERS:
            continue
        extra.append({"id": folder.id, "name": folder.name})
    if len(extra) > MAX_EXTRA_FOLDERS:
        raise ApiError(422, "too_many_folders", details={"max": MAX_EXTRA_FOLDERS})
    previous = {str(e["id"]) for e in await current_selection(conn, user_id, mail_account_id)}
    kept = {e["id"] for e in extra}
    await conn.execute(
        "update mail_accounts set extra_folders = %s where id = %s and user_id = %s",
        (Jsonb(extra), mail_account_id, user_id),
    )
    removed = previous - kept
    if removed:
        await conn.execute(
            "delete from mail_sync_cursors where mail_account_id = %s and user_id = %s"
            " and folder_id = any(%s)",
            (mail_account_id, user_id, sorted(removed)),
        )
    for folder_id in sorted(kept - previous):
        await cursors.get_or_create(conn, user_id, mail_account_id, folder_id)
    return extra
