"""Invitation links (#24): the only way into an organization. The CRM sends nothing (R1);
an admin shares the link from their own mail client.

`create_invitation` returns the raw token **once**; only its SHA-256 is stored, and the
token appears in no log, history row or audit metadata. #28 (first owner) and #32 (bulk)
reuse it.
"""

import hashlib
import secrets
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

import psycopg
from psycopg import sql

from crm.audit.service import log_audit, log_audit_as
from crm.auth.permissions import can, forbidden, is_known_role, is_owner_role
from crm.core import clock
from crm.core.errors import ApiError
from crm.core.text import is_email_address, normalize_email
from crm.tenant.context import OrgContext
from crm.tenant.tx import Connection

TTL = timedelta(days=14)
MAX_PENDING = 50
MESSAGE_MAX = 500
# Addresses in one "Ny period" batch (#32); MAX_PENDING still caps what is created.
BULK_MAX = 100


def hash_token(token: str) -> bytes:
    return hashlib.sha256(token.encode("ascii")).digest()


def invitation_url(base_url: str, token: str) -> str:
    return f"{base_url.rstrip('/')}/invite/{token}"


def state_of(row: dict[str, Any], now: datetime) -> str:
    if row["revoked_at"] is not None or row.get("deleted_at") is not None:
        return "revoked"
    if row["accepted_at"] is not None:
        return "accepted"
    if row["expires_at"] <= now:
        return "expired"
    return "pending"


_SELECT = sql.SQL(
    "select i.id, i.email, i.role, i.message, i.require_email_match, i.expires_at,"
    " i.accepted_at, i.revoked_at, i.created_at, i.created_by_user_id, i.deleted_at,"
    " u.display_name as created_by_name, m.status as created_by_status"
    " from invitations i"
    " left join users u on u.id = i.created_by_user_id"
    " left join memberships m"
    " on m.user_id = i.created_by_user_id and m.organization_id = i.organization_id"
)


def _check_role(ctx: OrgContext, role: str) -> None:
    if not is_known_role(role):
        raise ApiError(422, "validation_error", details={"fields": {"role": "literal_error"}})
    if is_owner_role(role) and not can(ctx, "members.manage_owners"):
        raise forbidden()


async def prepare_invitation(
    conn: Connection,
    *,
    organization_id: UUID,
    email: str,
    message: str | None,
    replace: bool,
    revoke: Callable[[UUID], Awaitable[None]],
) -> tuple[str, str | None]:
    """The checks before a new invitation, shared by org admins and the platform admin:
    a valid address that is not an active member, at most one pending invitation per
    address (`replace` revokes the old one through `revoke`) and at most MAX_PENDING.
    Returns the normalized address and message."""
    address = normalize_email(email)
    if not is_email_address(address):
        raise ApiError(422, "validation_error", details={"fields": {"email": "value_error"}})
    message = (message or "").strip() or None
    if message and len(message) > MESSAGE_MAX:
        raise ApiError(422, "validation_error", details={"fields": {"message": "string_too_long"}})

    cur = await conn.execute(
        "select 1 from memberships m join users u on u.id = m.user_id"
        " where m.organization_id = %s and m.status = 'active' and u.email = %s",
        (organization_id, address),
    )
    if await cur.fetchone():
        raise ApiError(409, "already_member", details={"email": address})

    cur = await conn.execute(
        "select id from invitations where organization_id = %s and email = %s"
        " and accepted_at is null and revoked_at is null and deleted_at is null",
        (organization_id, address),
    )
    existing = await cur.fetchone()
    if existing:
        if not replace:
            raise ApiError(409, "pending_invitation", details={"email": address})
        await revoke(existing["id"])

    cur = await conn.execute(
        "select count(*) as n from invitations where organization_id = %s"
        " and accepted_at is null and revoked_at is null and deleted_at is null"
        " and expires_at > %s",
        (organization_id, clock.now()),
    )
    row = await cur.fetchone()
    if row and row["n"] >= MAX_PENDING:
        raise ApiError(409, "too_many_invitations")
    return address, message


async def create_invitation(
    conn: Connection,
    ctx: OrgContext,
    email: str,
    role: str,
    *,
    message: str | None = None,
    require_email_match: bool = True,
    replace: bool = False,
) -> tuple[dict[str, Any], str]:
    """Create an invitation; returns the row and the raw token (shown once)."""
    if not can(ctx, "members.invite"):
        raise forbidden()
    _check_role(ctx, role)
    address, message = await prepare_invitation(
        conn,
        organization_id=ctx.org.id,
        email=email,
        message=message,
        replace=replace,
        revoke=lambda invitation_id: _revoke(conn, ctx, invitation_id),
    )

    invitation_id, token = await insert_invitation(
        conn,
        organization_id=ctx.org.id,
        email=address,
        role=role,
        message=message,
        require_email_match=require_email_match,
        actor_user_id=ctx.user.id,
        actor_type="user",
        request_id=ctx.request_id,
    )
    return await get_invitation(conn, ctx, invitation_id), token


async def create_invitations_bulk(
    conn: Connection,
    ctx: OrgContext,
    emails: list[str],
    role: str,
    *,
    message: str | None = None,
) -> tuple[list[tuple[dict[str, Any], str]], list[dict[str, str]]]:
    """ "Ny period" (#32): one invitation per valid, new address, all with the same role.

    Returns the created invitations with their raw tokens (shown once) and the skipped
    entries with a reason: `invalid`, `duplicate` (repeated in the batch),
    `already_member`, `pending_invitation` or `too_many_invitations`. Nothing is sent
    (R1); a pending invitation is never replaced here."""
    if not can(ctx, "members.invite"):
        raise forbidden()
    _check_role(ctx, role)
    created: list[tuple[dict[str, Any], str]] = []
    skipped: list[dict[str, str]] = []
    seen: set[str] = set()
    for raw in emails:
        address = normalize_email(raw)
        if not address:
            continue
        if not is_email_address(address):
            skipped.append({"email": address[:320], "reason": "invalid"})
            continue
        if address in seen:
            skipped.append({"email": address, "reason": "duplicate"})
            continue
        seen.add(address)
        try:
            row, token = await create_invitation(conn, ctx, address, role, message=message)
        except ApiError as error:
            if error.code not in ("already_member", "pending_invitation", "too_many_invitations"):
                raise
            skipped.append({"email": address, "reason": error.code})
            continue
        created.append((row, token))
    return created, skipped


async def insert_invitation(
    conn: Connection,
    *,
    organization_id: UUID,
    email: str,
    role: str,
    actor_user_id: UUID | None,
    actor_type: str,
    request_id: str | None,
    message: str | None = None,
    require_email_match: bool = True,
) -> tuple[UUID, str]:
    """Insert an invitation (an already normalized address, a known role) and its
    `member.invited` audit row; returns its id and the raw token. Callers check the
    permissions: `create_invitation` for members, #28's organization creation for the
    first owner."""
    token = secrets.token_urlsafe(32)
    try:
        cur = await conn.execute(
            """
            insert into invitations
                (organization_id, email, role, message, token_hash, require_email_match,
                 expires_at, created_by_user_id, updated_by_user_id)
            values (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            returning id
            """,
            (
                organization_id,
                email,
                role,
                message,
                hash_token(token),
                require_email_match,
                clock.now() + TTL,
                actor_user_id,
                actor_user_id,
            ),
        )
    except psycopg.errors.UniqueViolation:
        raise ApiError(409, "pending_invitation", details={"email": email}) from None
    created = await cur.fetchone()
    if created is None:  # insert ... returning always returns the row
        raise RuntimeError("insert into invitations returned no row")
    await log_audit_as(
        conn,
        organization_id=organization_id,
        actor_user_id=actor_user_id,
        actor_type=actor_type,
        request_id=request_id,
        action="member.invited",
        target=("invitation", created["id"]),
        metadata={"email": email, "role": role},
    )
    return created["id"], token


async def get_invitation(conn: Connection, ctx: OrgContext, invitation_id: UUID) -> dict[str, Any]:
    return await get_invitation_by_id(conn, ctx.org.id, invitation_id)


async def get_invitation_by_id(
    conn: Connection, organization_id: UUID, invitation_id: UUID
) -> dict[str, Any]:
    cur = await conn.execute(
        _SELECT + sql.SQL(" where i.organization_id = %s and i.id = %s and i.deleted_at is null"),
        (organization_id, invitation_id),
    )
    row = await cur.fetchone()
    if row is None:
        raise ApiError(404, "not_found")
    return row


async def list_invitations(conn: Connection, ctx: OrgContext) -> list[dict[str, Any]]:
    cur = await conn.execute(
        _SELECT
        + sql.SQL(
            " where i.organization_id = %s and i.deleted_at is null order by i.created_at desc"
        ),
        (ctx.org.id,),
    )
    return await cur.fetchall()


async def rotate(
    conn: Connection, ctx: OrgContext, invitation_id: UUID
) -> tuple[dict[str, Any], str]:
    """A new link for a pending or expired invitation; the old link stops working."""
    current = await get_invitation(conn, ctx, invitation_id)
    _check_role(ctx, current["role"])
    if current["accepted_at"] is not None or current["revoked_at"] is not None:
        raise ApiError(409, "invitation_closed")
    token = secrets.token_urlsafe(32)
    await conn.execute(
        "update invitations set token_hash = %s, expires_at = %s, updated_by_user_id = %s"
        " where organization_id = %s and id = %s",
        (hash_token(token), clock.now() + TTL, ctx.user.id, ctx.org.id, invitation_id),
    )
    await log_audit(conn, ctx, "invite.rotated", target=("invitation", invitation_id))
    return await get_invitation(conn, ctx, invitation_id), token


async def _revoke(conn: Connection, ctx: OrgContext, invitation_id: UUID) -> None:
    await revoke_as(
        conn,
        organization_id=ctx.org.id,
        actor_user_id=ctx.user.id,
        actor_type="user",
        request_id=ctx.request_id,
        invitation_id=invitation_id,
    )


async def revoke_as(
    conn: Connection,
    *,
    organization_id: UUID,
    actor_user_id: UUID | None,
    actor_type: str,
    request_id: str | None,
    invitation_id: UUID,
) -> None:
    """Revoke a pending invitation with an explicit actor (a member or the platform admin)."""
    await conn.execute(
        "update invitations set revoked_at = %s, revoked_by_user_id = %s, updated_by_user_id = %s"
        " where organization_id = %s and id = %s and revoked_at is null and accepted_at is null",
        (clock.now(), actor_user_id, actor_user_id, organization_id, invitation_id),
    )
    await log_audit_as(
        conn,
        organization_id=organization_id,
        actor_user_id=actor_user_id,
        actor_type=actor_type,
        request_id=request_id,
        action="invite.revoked",
        target=("invitation", invitation_id),
    )


async def revoke(conn: Connection, ctx: OrgContext, invitation_id: UUID) -> dict[str, Any]:
    current = await get_invitation(conn, ctx, invitation_id)
    _check_role(ctx, current["role"])
    if current["revoked_at"] is None and current["accepted_at"] is None:
        await _revoke(conn, ctx, invitation_id)
    return await get_invitation(conn, ctx, invitation_id)
