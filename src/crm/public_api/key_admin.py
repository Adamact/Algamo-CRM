"""API keys, admin side (#135): create, list, rename and revoke an organization's keys.

Inställningar → API calls these through crm.api.settings_api_keys (`api_keys.manage`,
owners and admins). Keys belong to the organization: a key keeps working when the
member who created it leaves, and the list says so ("har lämnat").

Creation, renames and revocation are field history (the `api_keys` trigger) and audit
rows (`api_key.created`, `api_key.renamed`, `api_key.revoked`) with the prefix and the
scopes, never the key or its hash.
"""

from collections.abc import Sequence
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from psycopg import errors

from crm.audit.service import log_audit
from crm.auth.permissions import permissions_for
from crm.core import clock
from crm.core.errors import ApiError
from crm.public_api.keys import generate_key
from crm.tenant.context import OrgContext
from crm.tenant.scoped import fetch_one_scoped, insert_scoped, update_scoped
from crm.tenant.tx import Connection

TABLE = "api_keys"
ENTITY = "api_key"
NAME_MAX = 100
# A key per integration; a runaway script that creates keys is stopped here.
MAX_ACTIVE_KEYS = 50
# A new prefix is drawn this often before giving up (62**8 values: a clash is unlikely).
PREFIX_ATTEMPTS = 5

Scope = Literal["read", "write"]
SCOPE_SETS: dict[str, tuple[Scope, ...]] = {
    "read": ("read",),
    "read_write": ("read", "write"),
}

_LIST = """
select k.*, u.display_name as created_by_name, m.status as created_by_status,
       m.role as created_by_role
from api_keys k
left join users u on u.id = k.created_by_user_id
left join memberships m
    on m.organization_id = k.organization_id and m.user_id = k.created_by_user_id
where k.organization_id = %(org)s and k.deleted_at is null and k.id = any(%(ids)s)
order by k.revoked_at is not null, k.created_at desc, k.id
"""


def clean_name(value: str) -> str:
    name = " ".join(value.split())
    if not name:
        raise ApiError(422, "invalid_field", details={"field": "name", "reason": "required"})
    if len(name) > NAME_MAX:
        raise ApiError(422, "invalid_field", details={"field": "name", "reason": "too_long"})
    return name


def state_of(row: dict[str, Any], now: datetime) -> str:
    if row["revoked_at"] is not None:
        return "revoked"
    if row["expires_at"] is not None and row["expires_at"] <= now:
        return "expired"
    return "active"


def key_json(row: dict[str, Any], now: datetime) -> dict[str, Any]:
    """The settings page's shape: never the key or its hash."""

    def iso(value: datetime | None) -> str | None:
        return value.isoformat() if value else None

    created_by = None
    if row["created_by_user_id"] is not None:
        created_by = {
            "id": str(row["created_by_user_id"]),
            "name": row["created_by_name"],
            # Left the organization (or was deactivated): the key keeps working.
            "active": row["created_by_status"] == "active",
            # Could make this key today. A creator demoted from admin keeps a key with
            # rights beyond their role, so admins are asked to review it as well.
            "can_manage_keys": row["created_by_status"] == "active"
            and row["created_by_role"] is not None
            and "api_keys.manage" in permissions_for(row["created_by_role"]),
        }
    return {
        "id": str(row["id"]),
        "name": row["name"],
        "prefix": row["key_prefix"],
        "scopes": list(row["scopes"]),
        "state": state_of(row, now),
        "expires_at": iso(row["expires_at"]),
        "last_used_at": iso(row["last_used_at"]),
        "revoked_at": iso(row["revoked_at"]),
        "created_at": row["created_at"].isoformat(),
        "created_by": created_by,
    }


async def _rows(conn: Connection, ctx: OrgContext, ids: Sequence[UUID]) -> list[dict[str, Any]]:
    cur = await conn.execute(_LIST, {"org": ctx.org.id, "ids": list(ids)})
    return [dict(row) for row in await cur.fetchall()]


async def list_keys(conn: Connection, ctx: OrgContext) -> list[dict[str, Any]]:
    """Active keys first, newest first; revoked keys stay listed for the record."""
    cur = await conn.execute(
        "select id from api_keys where organization_id = %s and deleted_at is null",
        (ctx.org.id,),
    )
    ids = [row["id"] for row in await cur.fetchall()]
    now = clock.now()
    return [key_json(row, now) for row in await _rows(conn, ctx, ids)]


async def get_key(conn: Connection, ctx: OrgContext, key_id: UUID) -> dict[str, Any]:
    rows = await _rows(conn, ctx, [key_id])
    if not rows:
        raise ApiError(404, "not_found")
    return key_json(rows[0], clock.now())


async def create_key(
    conn: Connection,
    ctx: OrgContext,
    *,
    name: str,
    scopes: Sequence[Scope],
    expires_at: datetime | None,
) -> tuple[dict[str, Any], str]:
    """The new key's settings shape and the key itself, which the caller shows once."""
    name = clean_name(name)
    now = clock.now()
    if expires_at is not None and expires_at <= now:
        raise ApiError(422, "invalid_field", details={"field": "expires_at", "reason": "past"})
    cur = await conn.execute(
        "select count(*) as n from api_keys where organization_id = %s and deleted_at is null"
        " and revoked_at is null and (expires_at is null or expires_at > now())",
        (ctx.org.id,),
    )
    active = await cur.fetchone()
    if active is not None and int(active["n"]) >= MAX_ACTIVE_KEYS:
        raise ApiError(409, "too_many_api_keys", details={"limit": MAX_ACTIVE_KEYS})
    for _ in range(PREFIX_ATTEMPTS):
        new = generate_key()
        try:
            async with conn.transaction():  # a savepoint: a prefix clash is retried
                row = await insert_scoped(
                    conn,
                    ctx,
                    TABLE,
                    {
                        "name": name,
                        "key_prefix": new.prefix,
                        "key_hash": new.hash,
                        "scopes": list(scopes),
                        "expires_at": expires_at,
                    },
                )
        except errors.UniqueViolation:
            continue
        await log_audit(
            conn,
            ctx,
            "api_key.created",
            target=(ENTITY, row["id"]),
            metadata={
                "key_prefix": new.prefix,
                "scopes": list(scopes),
                "expires_at": expires_at.isoformat() if expires_at else None,
            },
        )
        return await get_key(conn, ctx, row["id"]), new.key
    raise RuntimeError("could not draw a unique API key prefix")


async def _live(conn: Connection, ctx: OrgContext, key_id: UUID) -> dict[str, Any]:
    row = await fetch_one_scoped(conn, ctx, TABLE, key_id)
    if row is None:
        raise ApiError(404, "not_found")
    return dict(row)


async def rename_key(conn: Connection, ctx: OrgContext, key_id: UUID, name: str) -> dict[str, Any]:
    current = await _live(conn, ctx, key_id)
    name = clean_name(name)
    if name != current["name"]:
        await update_scoped(conn, ctx, TABLE, key_id, {"name": name})
        await log_audit(
            conn,
            ctx,
            "api_key.renamed",
            target=(ENTITY, key_id),
            metadata={"key_prefix": current["key_prefix"]},
        )
    return await get_key(conn, ctx, key_id)


async def revoke_key(conn: Connection, ctx: OrgContext, key_id: UUID) -> dict[str, Any]:
    """Revoke at once: the next request with the key gets 401. Revoking twice is a no-op."""
    current = await _live(conn, ctx, key_id)
    if current["revoked_at"] is None:
        await update_scoped(
            conn,
            ctx,
            TABLE,
            key_id,
            {"revoked_at": clock.now(), "revoked_by_user_id": ctx.user.id},
        )
        await log_audit(
            conn,
            ctx,
            "api_key.revoked",
            target=(ENTITY, key_id),
            metadata={"key_prefix": current["key_prefix"]},
        )
    return await get_key(conn, ctx, key_id)


def has_keys_from_departed_creators(rows: Sequence[dict[str, Any]]) -> bool:
    """Whether an active key was created by someone who has left, or who may no longer
    manage keys (demoted from admin): the review banner."""
    return any(
        row["state"] == "active" and row["created_by"] and not row["created_by"]["can_manage_keys"]
        for row in rows
    )
