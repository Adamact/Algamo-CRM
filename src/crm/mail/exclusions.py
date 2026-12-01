"""Addresses that are never synced (#78).

A **personal** exclusion (`user_id` = the user) applies to messages from that user's own
mailbox in that organization; an **organization-wide** one (`user_id` null, admins only)
to every mailbox linked to the organization. Patterns are `namn@domän.se` or `@domän.se`
(which also covers subdomains), normalized like #77 (lower case, IDN domains in ASCII).

`is_excluded` is registered into the ingestor's seam (#77), so the sync (#76) and the
per-address backfill (#79) both honour exclusions. Adding an exclusion queues a purge of
what is already stored (`crm.mail.purge`).
"""

from collections.abc import Sequence
from typing import Any, Literal
from uuid import UUID

from crm.auth.permissions import can, forbidden
from crm.core.errors import ApiError
from crm.mail.ingest import hooks
from crm.mail.ingest.normalize import domain_of, normalize_address
from crm.tenant.context import OrgContext
from crm.tenant.tx import Connection

Scope = Literal["personal", "org"]
ORG_PERMISSION = "org.settings.update"

_COLUMNS = (
    "id, user_id, pattern, reason, purge_status, purged_count, created_at, created_by_user_id"
)


def invalid_pattern() -> ApiError:
    """The UI shows "Ange en e-postadress eller en domän som börjar med @"."""
    return ApiError(422, "invalid_exclusion_pattern")


def normalize_pattern(raw: str) -> str:
    text = (raw or "").strip()
    if text.startswith("@"):
        address = normalize_address(f"x{text}")
        if address is None or "." not in domain_of(address):
            raise invalid_pattern()
        return "@" + domain_of(address)
    address = normalize_address(text)
    if address is None or "." not in domain_of(address) or address.count("@") != 1:
        raise invalid_pattern()
    return address


def matches(address: str, pattern: str) -> bool:
    """The Python twin of crm_mail_address_excluded() (migration 0027)."""
    if pattern.startswith("@"):
        return address.endswith(pattern) or address.endswith("." + pattern[1:])
    return address == pattern


async def active_patterns(conn: Connection, organization_id: UUID, user_id: UUID) -> list[str]:
    cur = await conn.execute(
        "select pattern from email_exclusions where organization_id = %s"
        " and deleted_at is null and (user_id is null or user_id = %s)",
        (organization_id, user_id),
    )
    return [row["pattern"] for row in await cur.fetchall()]


@hooks.register_exclusion
async def is_excluded(
    conn: Connection, organization_id: UUID, user_id: UUID, addresses: Sequence[str]
) -> bool:
    patterns = await active_patterns(conn, organization_id, user_id)
    return any(matches(address, pattern) for address in addresses for pattern in patterns)


async def _own_addresses(conn: Connection, user_id: UUID) -> set[str]:
    found: set[str] = set()
    cur = await conn.execute("select email from users where id = %s", (user_id,))
    row = await cur.fetchone()
    if row and (address := normalize_address(row["email"])):
        found.add(address)
    cur = await conn.execute(
        "select email_address from mail_accounts where user_id = %s and deleted_at is null",
        (user_id,),
    )
    for row in await cur.fetchall():
        if address := normalize_address(row["email_address"]):
            found.add(address)
    return found


def out(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "scope": "org" if row["user_id"] is None else "personal",
        "pattern": row["pattern"],
        "reason": row["reason"],
        "purge_status": row["purge_status"],
        "purged_count": row["purged_count"],
        "created_at": row["created_at"].isoformat(),
    }


async def list_exclusions(conn: Connection, ctx: OrgContext) -> list[dict[str, Any]]:
    """The caller's own personal exclusions and the organization-wide list."""
    cur = await conn.execute(
        f"select {_COLUMNS} from email_exclusions"  # noqa: S608 - fixed column list
        " where organization_id = %s and deleted_at is null"
        " and (user_id is null or user_id = %s) order by user_id nulls first, pattern",
        (ctx.org.id, ctx.user.id),
    )
    return [dict(row) for row in await cur.fetchall()]


def _check_scope(ctx: OrgContext, scope: Scope) -> None:
    if scope == "org" and not can(ctx, ORG_PERMISSION):
        raise forbidden()


async def create_exclusion(
    conn: Connection, ctx: OrgContext, raw_pattern: str, reason: str | None, scope: Scope
) -> dict[str, Any]:
    _check_scope(ctx, scope)
    pattern = normalize_pattern(raw_pattern)
    if any(matches(address, pattern) for address in await _own_addresses(conn, ctx.user.id)):
        raise ApiError(422, "own_address")
    reason = (reason or "").strip()[:500] or None
    cur = await conn.execute(
        "insert into email_exclusions (organization_id, user_id, pattern, reason,"  # noqa: S608 - fixed column list
        " created_by_user_id, updated_by_user_id) values (%s, %s, %s, %s, %s, %s)"
        " on conflict do nothing"
        f" returning {_COLUMNS}",
        (
            ctx.org.id,
            ctx.user.id if scope == "personal" else None,
            pattern,
            reason,
            ctx.user.id,
            ctx.user.id,
        ),
    )
    row = await cur.fetchone()
    if row is None:
        raise ApiError(409, "exclusion_exists")
    return dict(row)


async def remove_exclusion(conn: Connection, ctx: OrgContext, exclusion_id: UUID) -> dict[str, Any]:
    """Soft delete. Only the owner removes a personal one; admins the org-wide ones.
    Nothing is re-imported automatically."""
    cur = await conn.execute(
        f"select {_COLUMNS} from email_exclusions"  # noqa: S608 - fixed column list
        " where organization_id = %s and id = %s and deleted_at is null"
        " and (user_id is null or user_id = %s)",
        (ctx.org.id, exclusion_id, ctx.user.id),
    )
    row = await cur.fetchone()
    if row is None:
        raise ApiError(404, "not_found")
    _check_scope(ctx, "org" if row["user_id"] is None else "personal")
    await conn.execute(
        "update email_exclusions set deleted_at = now(), deleted_by_user_id = %s,"
        " updated_by_user_id = %s where organization_id = %s and id = %s",
        (ctx.user.id, ctx.user.id, ctx.org.id, exclusion_id),
    )
    return dict(row)


async def dry_run(conn: Connection, ctx: OrgContext, raw_pattern: str, scope: Scope) -> int:
    """How many stored messages adding this exclusion would purge (the confirmation)."""
    _check_scope(ctx, scope)
    pattern = normalize_pattern(raw_pattern)
    cur = await conn.execute(
        "select count(*) as n from email_messages m where m.organization_id = %(org)s"
        " and exists (select 1 from email_participants p"
        "   where p.organization_id = m.organization_id and p.email_message_id = m.id"
        "   and crm_mail_address_excluded(p.address, %(pattern)s))"
        " and (%(user)s::uuid is null or exists (select 1 from email_message_sources s"
        "   where s.organization_id = m.organization_id and s.email_message_id = m.id"
        "   and s.user_id = %(user)s::uuid))",
        {
            "org": ctx.org.id,
            "pattern": pattern,
            "user": ctx.user.id if scope == "personal" else None,
        },
    )
    row = await cur.fetchone()
    return int(row["n"]) if row else 0
