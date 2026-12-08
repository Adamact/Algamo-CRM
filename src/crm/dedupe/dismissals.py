""" "Inte dubbletter" (#63): a pair the organization keeps apart, for every member.

    dismissal = await dismiss(conn, ctx, "company", a, b)
    await revoke(conn, ctx, dismissal_id)          # "Ångra"

Never deleted: revoking sets `revoked_at`, so both steps stay in the history and the
audit log (`duplicates.dismissed`, `duplicates.dismissal_revoked`).
"""

from typing import Any
from uuid import UUID

from crm.audit.service import log_audit
from crm.core.errors import ApiError
from crm.dedupe.candidates import EntityType, ordered, summaries
from crm.tenant.context import OrgContext
from crm.tenant.tx import Connection

_TABLES = {"company": "companies", "person": "people"}


async def _assert_records(
    conn: Connection, ctx: OrgContext, entity_type: EntityType, ids: tuple[UUID, UUID]
) -> None:
    """Both records are this organization's, of this type: else 404 (never 403)."""
    cur = await conn.execute(
        f"select count(*) as n from {_TABLES[entity_type]}"  # noqa: S608 - fixed table names
        " where organization_id = %s and id = any(%s)",
        (ctx.org.id, list(ids)),
    )
    row = await cur.fetchone()
    if ids[0] == ids[1] or not row or row["n"] != 2:
        raise ApiError(404, "not_found")


def dismissal_out(row: Any, records: dict[UUID, dict[str, Any]] | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": str(row["id"]),
        "entity_type": row["entity_type"],
        "record_a_id": str(row["record_a_id"]),
        "record_b_id": str(row["record_b_id"]),
        "dismissed_at": row["dismissed_at"].isoformat(),
        "dismissed_by_name": row.get("dismissed_by_name"),
        "revoked_at": row["revoked_at"].isoformat() if row["revoked_at"] else None,
    }
    if records is not None:
        out["a"] = records.get(row["record_a_id"])
        out["b"] = records.get(row["record_b_id"])
    return out


async def dismiss(
    conn: Connection, ctx: OrgContext, entity_type: EntityType, x: UUID, y: UUID
) -> dict[str, Any]:
    pair = ordered(x, y)
    await _assert_records(conn, ctx, entity_type, pair)
    cur = await conn.execute(
        "insert into duplicate_dismissals (organization_id, entity_type, record_a_id,"
        " record_b_id, dismissed_by_user_id, created_by_user_id, updated_by_user_id)"
        " values (%s, %s, %s, %s, %s, %s, %s)"
        " on conflict (organization_id, entity_type, record_a_id, record_b_id)"
        " where revoked_at is null do nothing returning *",
        (ctx.org.id, entity_type, *pair, ctx.user.id, ctx.user.id, ctx.user.id),
    )
    row = await cur.fetchone()
    if row is None:  # already dismissed: the same answer, no second audit entry
        cur = await conn.execute(
            "select * from duplicate_dismissals where organization_id = %s and entity_type = %s"
            " and record_a_id = %s and record_b_id = %s and revoked_at is null",
            (ctx.org.id, entity_type, *pair),
        )
        existing = await cur.fetchone()
        assert existing is not None  # noqa: S101 - the conflict just found it
        return dismissal_out(existing)
    await log_audit(
        conn,
        ctx,
        "duplicates.dismissed",
        ("duplicate_dismissal", row["id"]),
        {"entity_type": entity_type, "record_a_id": str(pair[0]), "record_b_id": str(pair[1])},
    )
    return dismissal_out(row)


async def revoke(conn: Connection, ctx: OrgContext, dismissal_id: UUID) -> dict[str, Any]:
    cur = await conn.execute(
        "update duplicate_dismissals set revoked_at = now(), revoked_by_user_id = %s,"
        " updated_by_user_id = %s where organization_id = %s and id = %s"
        " and revoked_at is null returning *",
        (ctx.user.id, ctx.user.id, ctx.org.id, dismissal_id),
    )
    row = await cur.fetchone()
    if row is None:
        cur = await conn.execute(
            "select 1 from duplicate_dismissals where organization_id = %s and id = %s",
            (ctx.org.id, dismissal_id),
        )
        if await cur.fetchone() is None:
            raise ApiError(404, "not_found")
        raise ApiError(409, "dismissal_already_revoked")
    await log_audit(
        conn,
        ctx,
        "duplicates.dismissal_revoked",
        ("duplicate_dismissal", row["id"]),
        {
            "entity_type": row["entity_type"],
            "record_a_id": str(row["record_a_id"]),
            "record_b_id": str(row["record_b_id"]),
        },
    )
    return dismissal_out(row)


async def list_dismissals(
    conn: Connection, ctx: OrgContext, entity_type: EntityType
) -> list[dict[str, Any]]:
    """ "Visa avfärdade": the active dismissals, newest first, with both records."""
    cur = await conn.execute(
        "select d.*, u.display_name as dismissed_by_name from duplicate_dismissals d"
        " left join users u on u.id = d.dismissed_by_user_id"
        " where d.organization_id = %s and d.entity_type = %s and d.revoked_at is null"
        " order by d.dismissed_at desc limit 500",
        (ctx.org.id, entity_type),
    )
    rows = await cur.fetchall()
    records = await summaries(
        conn, ctx, entity_type, [i for r in rows for i in (r["record_a_id"], r["record_b_id"])]
    )
    return [dismissal_out(row, records) for row in rows]
