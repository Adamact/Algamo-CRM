"""Shared parts of the Kunder API shapes (#39): who created and last changed a record,
and whether it is in the Papperskorg (record pages show a banner and read-only fields)."""

from collections.abc import Mapping, Sequence
from typing import Any
from uuid import UUID

from crm.tenant.tx import Connection


async def user_names(conn: Connection, rows: Sequence[Mapping[str, Any]]) -> dict[UUID, str]:
    ids = {
        row[column]
        for row in rows
        for column in ("created_by_user_id", "updated_by_user_id")
        if row.get(column)
    }
    if not ids:
        return {}
    cur = await conn.execute("select id, display_name from users where id = any(%s)", (list(ids),))
    return {r["id"]: r["display_name"] for r in await cur.fetchall()}


def audit_fields(row: Mapping[str, Any], names: Mapping[UUID, str]) -> dict[str, Any]:
    deleted = row.get("deleted_at")
    return {
        "created_by": names.get(row.get("created_by_user_id")),  # type: ignore[arg-type]
        "updated_by": names.get(row.get("updated_by_user_id")),  # type: ignore[arg-type]
        "deleted_at": deleted.isoformat() if deleted else None,
    }
