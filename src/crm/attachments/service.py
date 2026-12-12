"""The quote's PDF (#122): "Ladda upp PDF", versions, "Ladda ner", "Ta bort", "Återställ".

    row, created = await upload(ctx, settings, quote_id, "Offert Åkeri AB.pdf", content)

- Only PDFs (the first bytes are `%PDF-`) of at most 10 MB: otherwise 422
  `attachment_invalid` ("Endast PDF-filer upp till 10 MB stöds").
- A file identical (sha256) to the current version adds nothing: `created` is False and
  the UI says "Filen är redan uppladdad".
- `version` is max + 1 over every version, deleted ones included, allocated while the
  quote row is locked, so two uploads at once get 2 and 3.
- The file is encrypted with a key of its own (crm.attachments.crypto) and written to
  CRM_FILES_DIR before the row is inserted; a failed insert leaves an orphan the sweep
  removes (`sweep_files`, daily).
- "Ta bort" is a soft delete; deleted versions are listed under "Visa borttagna" and
  restored with `records.restore_any`, or `records.restore_own` by whoever deleted them.

Every upload, deletion and restore is in the quote's Historik and the audit log.
"""

import asyncio
import hashlib
import logging
import re
import time
import unicodedata
import uuid
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from crm.attachments import crypto
from crm.attachments.entity import ENTITY
from crm.audit.service import log_audit
from crm.auth.permissions import can, forbidden
from crm.core.config import Settings
from crm.core.db import Database
from crm.core.errors import ApiError
from crm.entities.soft_delete import ensure_may_restore
from crm.kunder import quotes
from crm.kunder.timeline_children import ChildEvent, Description, register_child_timeline_source
from crm.security.keyring import keyring_from_settings
from crm.storage.files import TEMP_PREFIX, FileStore
from crm.tenant.context import OrgContext
from crm.tenant.tx import Connection, org_tx, system_tx

logger = logging.getLogger("crm.attachments")

QUOTE = "quote"
MAX_BYTES = 10 * 1024 * 1024
PDF_MAGIC = b"%PDF-"
CONTENT_TYPE = "application/pdf"
FILE_NAME_LIMIT = 255
DEFAULT_FILE_NAME = "offert.pdf"
# A file without a row is deleted by the sweep only once it is this old: an upload writes
# the file a moment before its row commits.
ORPHAN_GRACE_SECONDS = 3600

_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")


def file_store(settings: Settings) -> FileStore:
    return FileStore(settings.crm_files_dir)


def clean_file_name(name: str | None) -> str:
    """The original name as the user sees it: NFC, the last path segment only, no control
    characters, at most 255 characters with the `.pdf` ending kept."""
    value = unicodedata.normalize("NFC", name or "")
    value = re.split(r"[/\\]", value)[-1]
    value = _CONTROL.sub("", value)
    value = "".join(ch for ch in value if unicodedata.category(ch) not in ("Cf", "Zl", "Zp"))
    value = " ".join(value.split()).strip(" .")
    if not value:
        return DEFAULT_FILE_NAME
    if not value.lower().endswith(".pdf"):
        value = f"{value}.pdf"
    if len(value) > FILE_NAME_LIMIT:
        value = value[: FILE_NAME_LIMIT - 4].rstrip(" .") + ".pdf"
    return value


def storage_key(org_id: UUID, quote_id: UUID, attachment_id: UUID) -> str:
    return f"{org_id}/quotes/{quote_id}/{attachment_id}.pdf.enc"


def check_content(content: bytes) -> None:
    if not content or len(content) > MAX_BYTES or not content.startswith(PDF_MAGIC):
        raise ApiError(422, "attachment_invalid")


_SELECT = (
    "select a.*, u.display_name as uploaded_by_name from attachments a"
    " left join users u on u.id = a.created_by_user_id"
)


async def list_for_quote(
    conn: Connection, ctx: OrgContext, quote_id: UUID, *, include_deleted: bool = False
) -> list[dict[str, Any]]:
    await quotes.live_quote(conn, ctx, quote_id)
    cur = await conn.execute(
        _SELECT
        + " where a.organization_id = %s and a.target_type = %s and a.target_id = %s"
        + ("" if include_deleted else " and a.deleted_at is null")
        + " order by a.version desc",
        (ctx.org.id, QUOTE, quote_id),
    )
    return [dict(row) for row in await cur.fetchall()]


async def current_pdf(conn: Connection, org_id: UUID, quote_id: UUID) -> dict[str, Any] | None:
    """The quote's current PDF: its newest live version."""
    cur = await conn.execute(
        "select * from attachments where organization_id = %s and target_type = %s"
        " and target_id = %s and deleted_at is null order by version desc limit 1",
        (org_id, QUOTE, quote_id),
    )
    row = await cur.fetchone()
    return dict(row) if row else None


async def upload(
    ctx: OrgContext, settings: Settings, quote_id: UUID, file_name: str | None, content: bytes
) -> tuple[dict[str, Any], bool]:
    name = clean_file_name(file_name)
    digest = hashlib.sha256(content).hexdigest()
    store = file_store(settings)
    async with org_tx(ctx) as conn:
        # The quote first: another organization's id is 404 whatever the file is.
        await quotes.live_quote(conn, ctx, quote_id, lock=True)
        check_content(content)
        current = await current_pdf(conn, ctx.org.id, quote_id)
        if current is not None and current["sha256"] == digest:
            return current, False
        cur = await conn.execute(
            "select coalesce(max(version), 0) + 1 as next from attachments"
            " where organization_id = %s and target_type = %s and target_id = %s",
            (ctx.org.id, QUOTE, quote_id),
        )
        version_row = await cur.fetchone()
        assert version_row is not None  # noqa: S101 - an aggregate always returns a row
        attachment_id = uuid.uuid4()
        key = storage_key(ctx.org.id, quote_id, attachment_id)
        sealed, key_enc = crypto.seal(keyring_from_settings(settings), attachment_id, content)
        await asyncio.to_thread(store.write, key, sealed)
        cur = await conn.execute(
            "insert into attachments (id, organization_id, target_type, target_id, file_name,"
            " content_type, size_bytes, sha256, storage_key, key_enc, version,"
            " created_by_user_id, updated_by_user_id)"
            " values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) returning *",
            (
                attachment_id, ctx.org.id, QUOTE, quote_id, name, CONTENT_TYPE, len(content),
                digest, key, key_enc, version_row["next"], ctx.user.id, ctx.user.id,
            ),
        )  # fmt: skip
        row = await cur.fetchone()
        assert row is not None  # noqa: S101 - insert ... returning
        await log_audit(
            conn,
            ctx,
            "attachment.uploaded",
            target=(quotes.ENTITY, quote_id),
            metadata={
                "attachment_id": str(attachment_id),
                "version": row["version"],
                "size_bytes": len(content),
            },
        )
    return dict(row), True


async def _row(
    conn: Connection, ctx: OrgContext, attachment_id: UUID, *, deleted: bool | None = False
) -> dict[str, Any]:
    """The attachment of a live quote of this organization (404 otherwise). `deleted`:
    False only live rows, True only deleted ones, None either."""
    condition = {False: " and a.deleted_at is null", True: " and a.deleted_at is not null"}
    cur = await conn.execute(
        _SELECT
        + " where a.organization_id = %s and a.id = %s"
        + (condition[deleted] if deleted is not None else ""),
        (ctx.org.id, attachment_id),
    )
    row = await cur.fetchone()
    if row is None:
        raise ApiError(404, "not_found")
    await quotes.live_quote(conn, ctx, row["target_id"])
    return dict(row)


async def get_attachment(conn: Connection, ctx: OrgContext, attachment_id: UUID) -> dict[str, Any]:
    return await _row(conn, ctx, attachment_id)


async def read_content(settings: Settings, row: dict[str, Any]) -> bytes:
    store = file_store(settings)
    try:
        sealed = await asyncio.to_thread(store.read, row["storage_key"])
    except FileNotFoundError:
        logger.error("an attachment's file is missing", extra={"attachment_id": str(row["id"])})
        raise ApiError(410, "attachment_missing") from None
    try:
        return crypto.open_sealed(
            keyring_from_settings(settings), row["id"], row["key_enc"], sealed
        )
    except crypto.AttachmentUnreadable:
        # Damaged on disk, or put back from another run than the database's.
        logger.error("an attachment's file is unreadable", extra={"attachment_id": str(row["id"])})
        raise ApiError(410, "attachment_missing") from None


async def delete(conn: Connection, ctx: OrgContext, attachment_id: UUID) -> None:
    if not can(ctx, "records.delete"):
        raise forbidden()
    row = await _row(conn, ctx, attachment_id)
    await conn.execute(
        "update attachments set deleted_at = now(), deleted_by_user_id = %s,"
        " updated_by_user_id = %s where organization_id = %s and id = %s",
        (ctx.user.id, ctx.user.id, ctx.org.id, attachment_id),
    )
    await log_audit(
        conn,
        ctx,
        "attachment.deleted",
        target=(quotes.ENTITY, row["target_id"]),
        metadata={"attachment_id": str(attachment_id), "version": row["version"]},
    )


async def restore(conn: Connection, ctx: OrgContext, attachment_id: UUID) -> dict[str, Any]:
    row = await _row(conn, ctx, attachment_id, deleted=True)
    ensure_may_restore(ctx, row["deleted_by_user_id"])
    await conn.execute(
        "update attachments set deleted_at = null, deleted_by_user_id = null,"
        " updated_by_user_id = %s where organization_id = %s and id = %s",
        (ctx.user.id, ctx.org.id, attachment_id),
    )
    await log_audit(
        conn,
        ctx,
        "attachment.restored",
        target=(quotes.ENTITY, row["target_id"]),
        metadata={"attachment_id": str(attachment_id), "version": row["version"]},
    )
    return await _row(conn, ctx, attachment_id)


def download_path(ctx: OrgContext, attachment_id: UUID) -> str:
    return f"/api/o/{ctx.org.slug}/attachments/{attachment_id}"


def present(ctx: OrgContext, row: dict[str, Any], current_id: UUID | None) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "file_name": row["file_name"],
        "size_bytes": row["size_bytes"],
        "version": row["version"],
        "is_current": row["id"] == current_id,
        "uploaded_by": (
            {"id": str(row["created_by_user_id"]), "name": row.get("uploaded_by_name")}
            if row["created_by_user_id"]
            else None
        ),
        "created_at": row["created_at"].isoformat(),
        "deleted_at": row["deleted_at"].isoformat() if row["deleted_at"] else None,
        "download_url": download_path(ctx, row["id"]),
    }


# --- the sweep: files without a row ---------------------------------------------------------


@dataclass
class SweepResult:
    organizations: int = 0
    deleted: int = 0
    kept: int = 0


def _attachment_id(key: str) -> UUID | None:
    name = key.rsplit("/", 1)[-1]
    try:
        return UUID(name.split(".", 1)[0])
    except ValueError:
        return None


async def sweep_files(db: Database, settings: Settings, *, now: float | None = None) -> SweepResult:
    """Delete stored files whose row is gone (a GDPR erasure, an offboarded organization's
    purge, an upload whose transaction rolled back) and stale temporary files. Rows are
    read per organization with RLS, as the system; a file younger than the grace period is
    left alone."""
    store = file_store(settings)
    moment = time.time() if now is None else now
    result = SweepResult()
    for top in await asyncio.to_thread(store.top_level):
        try:
            org_id = UUID(top)
        except ValueError:
            continue
        result.organizations += 1
        async with system_tx(db, org_id) as conn:
            cur = await conn.execute(
                "select id from attachments where organization_id = %s", (org_id,)
            )
            known = {row["id"] for row in await cur.fetchall()}
        found = await asyncio.to_thread(lambda prefix=top: list(store.files(prefix)))
        for stored in found:
            if moment - stored.modified_at < ORPHAN_GRACE_SECONDS:
                result.kept += 1
                continue
            name = stored.key.rsplit("/", 1)[-1]
            attachment_id = _attachment_id(stored.key)
            if name.startswith(TEMP_PREFIX) or attachment_id is None or attachment_id not in known:
                await asyncio.to_thread(store.remove_path, stored.key)
                result.deleted += 1
            else:
                result.kept += 1
        await asyncio.to_thread(store.prune_empty_dirs, top)
    return result


# --- the quote's Historik --------------------------------------------------------------------

_MESSAGES = {
    "created": "kunder.child.quotePdfUploaded",
    "deleted": "kunder.child.quotePdfDeleted",
    "restored": "kunder.child.quotePdfRestored",
}


async def _describe(conn: Connection, event: ChildEvent) -> Description | None:
    key = _MESSAGES.get(event.action)
    if key is None:
        return None
    return Description(key, {"version": event.child.get("version")})


register_child_timeline_source(ENTITY, quotes.ENTITY, "target_id", _describe)
