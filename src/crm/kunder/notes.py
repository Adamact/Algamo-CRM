"""Notes (Anteckningar, #40): create, read, autosave, delete/restore and links.

A note links to one or more companies, contacts and deals through `note_links` (exactly
one target per row, composite org FKs). Unlinking soft-deletes the link row and linking
again restores it, so nothing is hard-deleted. The body is sanitized and its text
extracted on the server (crm.kunder.prosemirror); a client `body_text` is never used.
"""

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any
from uuid import UUID

from psycopg import sql
from psycopg.types.json import Jsonb

from crm.core.errors import ApiError
from crm.entities import soft_delete as trash
from crm.kunder.note_entity import LINK_COLUMNS
from crm.kunder.prosemirror import InvalidBody, extract_text, first_line, sanitize
from crm.privacy.activity import touch_contact_activity
from crm.tenant.context import OrgContext
from crm.tenant.scoped import fetch_one_scoped, insert_scoped, update_scoped
from crm.tenant.tx import Connection

TARGET_TABLES = {"company": "companies", "person": "people", "deal": "deals"}


def invalid(field: str, reason: str = "invalid") -> ApiError:
    return ApiError(422, "invalid_field", details={"field": field, "reason": reason})


def clean_body(body: Any) -> tuple[dict[str, Any], str]:
    try:
        doc = sanitize(body)
    except InvalidBody:
        raise invalid("body") from None
    return doc, extract_text(doc)


def clean_title(title: Any) -> str | None:
    if title is None:
        return None
    if not isinstance(title, str) or len(title.strip()) > 200:
        raise invalid("title")
    return title.strip() or None


async def _live_target(conn: Connection, ctx: OrgContext, entity: str, target_id: UUID) -> None:
    table = TARGET_TABLES.get(entity)
    if table is None:
        raise invalid("entity_type")
    cur = await conn.execute(
        sql.SQL(
            "select 1 from {} where organization_id = %s and id = %s and deleted_at is null"
        ).format(sql.Identifier(table)),
        (ctx.org.id, target_id),
    )
    if await cur.fetchone() is None:
        raise ApiError(404, "not_found")


async def set_link(
    conn: Connection, ctx: OrgContext, note_id: UUID, entity: str, target_id: UUID
) -> UUID:
    """Link the note to a record (restoring an earlier removed link); returns the link id."""
    column = LINK_COLUMNS.get(entity)
    if column is None:
        raise invalid("entity_type")
    await _live_target(conn, ctx, entity, target_id)
    if entity == "person":
        await touch_contact_activity(conn, ctx.org.id, target_id)
    names = {"column": sql.Identifier(column)}
    cur = await conn.execute(
        sql.SQL(
            "select id from note_links where organization_id = %s and note_id = %s"
            " and {column} = %s and deleted_at is null"
        ).format(**names),
        (ctx.org.id, note_id, target_id),
    )
    row = await cur.fetchone()
    if row is not None:
        return row["id"]
    cur = await conn.execute(
        sql.SQL(
            "update note_links set deleted_at = null, deleted_by_user_id = null,"
            " updated_by_user_id = %s where id = (select id from note_links"
            " where organization_id = %s and note_id = %s and {column} = %s"
            " and deleted_at is not null order by deleted_at desc limit 1) returning id"
        ).format(**names),
        (ctx.user.id, ctx.org.id, note_id, target_id),
    )
    row = await cur.fetchone()
    if row is not None:
        return row["id"]
    inserted = await insert_scoped(conn, ctx, "note_links", {"note_id": note_id, column: target_id})
    return inserted["id"]


async def remove_link(conn: Connection, ctx: OrgContext, note_id: UUID, link_id: UUID) -> None:
    await live_note(conn, ctx, note_id)
    cur = await conn.execute(
        "update note_links set deleted_at = now(), deleted_by_user_id = %s, updated_by_user_id = %s"
        " where organization_id = %s and note_id = %s and id = %s and deleted_at is null",
        (ctx.user.id, ctx.user.id, ctx.org.id, note_id, link_id),
    )
    if not cur.rowcount:
        raise ApiError(404, "not_found")


async def live_note(conn: Connection, ctx: OrgContext, note_id: UUID) -> dict[str, Any]:
    row = await fetch_one_scoped(conn, ctx, "notes", note_id)
    if row is None:
        raise ApiError(404, "not_found")
    return dict(row)


async def create_note(
    conn: Connection,
    ctx: OrgContext,
    *,
    title: Any,
    body: Any,
    links: Sequence[tuple[str, UUID]],
) -> dict[str, Any]:
    if not links:
        raise invalid("links", "required")
    doc, text = clean_body(body)
    row = dict(
        await insert_scoped(
            conn,
            ctx,
            "notes",
            {"title": clean_title(title), "body": Jsonb(doc), "body_text": text},
        )
    )
    for entity, target_id in dict.fromkeys(links):
        await set_link(conn, ctx, row["id"], entity, target_id)
    return row


async def update_note(
    conn: Connection,
    ctx: OrgContext,
    note_id: UUID,
    *,
    values: Mapping[str, Any],
    expected_updated_at: datetime,
) -> dict[str, Any]:
    """Autosave: 409 `note_conflict` with who saved in between, the local text stays."""
    current = await live_note(conn, ctx, note_id)
    changes: dict[str, Any] = {}
    if "title" in values:
        changes["title"] = clean_title(values["title"])
    if "body" in values:
        doc, changes["body_text"] = clean_body(values["body"])
        changes["body"] = Jsonb(doc)
    cur = await conn.execute(
        "select updated_at, (select display_name from users where id = updated_by_user_id)"
        " as name from notes where organization_id = %s and id = %s for update",
        (ctx.org.id, note_id),
    )
    locked = await cur.fetchone()
    if locked is None:
        raise ApiError(404, "not_found")
    if locked["updated_at"] != expected_updated_at:
        raise ApiError(409, "note_conflict", details={"changed_by": locked["name"]})
    if not changes:
        return current
    row = await update_scoped(conn, ctx, "notes", note_id, changes)
    if row is None:
        raise ApiError(404, "not_found")
    return dict(row)


async def delete_note(conn: Connection, ctx: OrgContext, note_id: UUID) -> None:
    if not await trash.soft_delete(conn, ctx, "note", [note_id]):
        raise ApiError(404, "not_found")


async def restore_note(conn: Connection, ctx: OrgContext, note_id: UUID) -> None:
    result = await trash.restore(conn, ctx, "note", [note_id])
    if note_id in result.restored:
        return
    failure = result.failed.get(note_id)
    if failure is None:
        raise ApiError(404, "not_found")
    raise ApiError(403 if failure.get("code") == "forbidden" else 409, str(failure.get("code")))


async def present(
    conn: Connection, ctx: OrgContext, rows: Sequence[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    """API shape with authors and link chips (record names, deleted flags)."""
    ids = [row["id"] for row in rows]
    cur = await conn.execute(
        "select l.id, l.note_id, l.company_id, l.person_id, l.deal_id,"
        " coalesce(c.name, nullif(btrim(concat_ws(' ', p.first_name, p.last_name)), ''),"
        " d.name) as name,"
        " coalesce(c.deleted_at, p.deleted_at, d.deleted_at) is not null as deleted"
        " from note_links l"
        " left join companies c on c.id = l.company_id and c.organization_id = l.organization_id"
        " left join people p on p.id = l.person_id and p.organization_id = l.organization_id"
        " left join deals d on d.id = l.deal_id and d.organization_id = l.organization_id"
        " where l.organization_id = %s and l.note_id = any(%s) and l.deleted_at is null"
        " order by l.created_at",
        (ctx.org.id, ids),
    )
    links: dict[UUID, list[dict[str, Any]]] = {}
    for link in await cur.fetchall():
        entity = next(e for e, column in LINK_COLUMNS.items() if link[column])
        links.setdefault(link["note_id"], []).append(
            {
                "id": str(link["id"]),
                "entity_type": entity,
                "record_id": str(link[LINK_COLUMNS[entity]]),
                "name": link["name"],
                "deleted": link["deleted"],
            }
        )
    authors = {row["created_by_user_id"] for row in rows if row["created_by_user_id"]}
    cur = await conn.execute(
        "select id, display_name from users where id = any(%s)", (list(authors),)
    )
    names = {r["id"]: r["display_name"] for r in await cur.fetchall()}
    return [
        {
            "id": str(row["id"]),
            "title": row["title"],
            "body": row["body"],
            "preview": first_line(row["body_text"], 160),
            "author": names.get(row["created_by_user_id"]),
            "author_id": str(row["created_by_user_id"]) if row["created_by_user_id"] else None,
            "links": links.get(row["id"], []),
            "created_at": row["created_at"].isoformat(),
            "updated_at": row["updated_at"].isoformat(),
        }
        for row in rows
    ]


async def notes_for(
    conn: Connection, ctx: OrgContext, entity: str, target_id: UUID
) -> list[dict[str, Any]]:
    column = LINK_COLUMNS.get(entity)
    if column is None:
        raise invalid("entity_type")
    cur = await conn.execute(
        sql.SQL(
            "select n.* from notes n join note_links l"
            " on l.note_id = n.id and l.organization_id = n.organization_id"
            " where n.organization_id = %s and l.{column} = %s and l.deleted_at is null"
            " and n.deleted_at is null order by n.created_at desc limit 200"
        ).format(column=sql.Identifier(column)),
        (ctx.org.id, target_id),
    )
    return await present(conn, ctx, await cur.fetchall())
