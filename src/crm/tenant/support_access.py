"""Support access (#33): an owner grants the platform admin temporary, audited access.

- An owner creates a grant (`support_access_grants`): a level ("Endast läsa" or "Läsa och
  ändra"), a duration of at most 24 hours and a reason. Owners see every grant and revoke
  the active ones.
- The platform admin has no membership. On each of their requests in an organization,
  `get_org_context` asks `crm_support_access()` (a definer function) for an active grant
  and, if there is one, works with a virtual membership: role `read_only` or `member`
  (the #17 matrix rows). The grant is re-checked on every request, so revocation and
  expiry apply to the next one.
- Transactions in a support session set `app.actor_type = 'support'`: the history shows
  "{namn} (support)" and the audit log the support actor.
- A support session never touches a mailbox: the mail routes refuse it
  (`refuse_support_session`), so the platform admin's own mailbox cannot be linked into
  the organization, and drafts are never created for it.
- Audit: `support.granted`, `support.revoked`, `support.session_started` (the first
  request with a grant) and `support.expired` (written by the `support_access_expiry`
  job once a grant ran out without being revoked).
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal, get_args
from uuid import UUID

from crm.audit.service import log_audit, log_audit_as
from crm.core import clock
from crm.core.db import Database
from crm.core.errors import ApiError
from crm.tenant.tx import Connection, org_tx, system_tx, user_tx

if TYPE_CHECKING:
    from crm.auth.deps import CurrentUser
    from crm.tenant.context import OrgContext

Level = Literal["read_only", "read_write"]
LEVELS: tuple[Level, ...] = get_args(Level)
# The role of the virtual membership (crm.auth.permissions.MATRIX).
ROLE_FOR_LEVEL: dict[str, str] = {"read_only": "read_only", "read_write": "member"}
DURATION_HOURS = (1, 2, 8, 24)
DEFAULT_HOURS = 2
MAX_DURATION = timedelta(hours=24)


@dataclass(frozen=True)
class SupportSession:
    """The grant a platform admin works under in this request."""

    grant_id: UUID
    level: str
    expires_at: datetime
    session_started_at: datetime | None


async def find_active_grant(
    db: Database, user: "CurrentUser", org_slug: str
) -> dict[str, Any] | None:
    """The organization and the active grant, or None. The caller checks that the user is
    a platform admin first; grants are only ever made out to platform admins."""
    async with user_tx(db, user.id) as conn:
        cur = await conn.execute(
            "select * from crm_support_access(%s, %s, %s)", (user.id, org_slug, clock.now())
        )
        return await cur.fetchone()


async def start_session(ctx: "OrgContext") -> None:
    """Writes `support.session_started` on the first request made with a grant."""
    if ctx.support is None or ctx.support.session_started_at is not None:
        return
    async with org_tx(ctx, audit=False) as conn:
        cur = await conn.execute(
            "update support_access_grants set session_started_at = %s"
            " where organization_id = %s and id = %s and session_started_at is null"
            " returning id",
            (clock.now(), ctx.org.id, ctx.support.grant_id),
        )
        if await cur.fetchone() is None:
            return  # a parallel request wrote it
        await log_audit(
            conn,
            ctx,
            "support.session_started",
            target=("support_access_grant", ctx.support.grant_id),
            metadata={
                "level": ctx.support.level,
                "expires_at": ctx.support.expires_at.isoformat(),
            },
        )


async def support_orgs(db: Database, user_id: UUID) -> list[dict[str, Any]]:
    """The organizations the platform admin has an active grant in (the org switcher)."""
    async with user_tx(db, user_id) as conn:
        cur = await conn.execute(
            "select * from crm_support_orgs(%s, %s) order by name, slug", (user_id, clock.now())
        )
        return list(await cur.fetchall())


def refuse_support_session(ctx: "OrgContext") -> None:
    if ctx.support is not None:
        raise ApiError(403, "support_session_not_allowed")


# --- the owner's side ---------------------------------------------------------------------

_SELECT = """
select g.id, g.granted_to_user_id, g.granted_by_user_id, g.level, g.starts_at,
       g.expires_at, g.reason, g.revoked_at, g.revoked_by_user_id, g.session_started_at,
       g.created_at, gt.display_name as granted_to_name, gb.display_name as granted_by_name,
       rb.display_name as revoked_by_name
from support_access_grants g
left join users gt on gt.id = g.granted_to_user_id
left join users gb on gb.id = g.granted_by_user_id
left join users rb on rb.id = g.revoked_by_user_id
where g.organization_id = %s
"""


def status_of(row: dict[str, Any], now: datetime) -> str:
    if row["revoked_at"] is not None:
        return "revoked"
    if row["expires_at"] <= now:
        return "expired"
    return "active"


def present(row: dict[str, Any], now: datetime) -> dict[str, Any]:
    def iso(value: datetime | None) -> str | None:
        return value.isoformat() if value else None

    return {
        "id": str(row["id"]),
        "granted_to": {"id": str(row["granted_to_user_id"]), "name": row["granted_to_name"]},
        "granted_by": {"id": str(row["granted_by_user_id"]), "name": row["granted_by_name"]},
        "level": row["level"],
        "reason": row["reason"],
        "starts_at": iso(row["starts_at"]),
        "expires_at": iso(row["expires_at"]),
        "revoked_at": iso(row["revoked_at"]),
        "revoked_by": (
            {"id": str(row["revoked_by_user_id"]), "name": row["revoked_by_name"]}
            if row["revoked_by_user_id"]
            else None
        ),
        "session_started_at": iso(row["session_started_at"]),
        "status": status_of(row, now),
    }


async def list_grants(conn: Connection, org_id: UUID) -> list[dict[str, Any]]:
    cur = await conn.execute(_SELECT + " order by g.created_at desc, g.id limit 100", (org_id,))
    return list(await cur.fetchall())


async def get_grant(conn: Connection, org_id: UUID, grant_id: UUID) -> dict[str, Any] | None:
    cur = await conn.execute(_SELECT + " and g.id = %s", (org_id, grant_id))
    return await cur.fetchone()


async def platform_admins(conn: Connection, admin_ids: frozenset[UUID]) -> list[dict[str, Any]]:
    """The platform admins an owner can grant access to (active accounts only)."""
    if not admin_ids:
        return []
    cur = await conn.execute(
        "select id, display_name from users where id = any(%s) and is_active"
        " order by display_name, id",
        (list(admin_ids),),
    )
    return [{"id": str(r["id"]), "name": r["display_name"]} for r in await cur.fetchall()]


async def create_grant(
    conn: Connection,
    ctx: "OrgContext",
    *,
    admin_ids: frozenset[UUID],
    granted_to: UUID | None,
    level: str,
    hours: int,
    reason: str,
) -> UUID:
    admins = await platform_admins(conn, admin_ids)
    ids = [UUID(a["id"]) for a in admins]
    if granted_to is None:
        if len(ids) != 1:
            # None configured, or several: the owner must choose.
            raise ApiError(422, "invalid_field", details={"field": "granted_to_user_id"})
        granted_to = ids[0]
    if granted_to not in ids:
        raise ApiError(422, "invalid_field", details={"field": "granted_to_user_id"})
    if level not in LEVELS:
        raise ApiError(422, "invalid_field", details={"field": "level"})
    if hours not in DURATION_HOURS:
        raise ApiError(422, "invalid_field", details={"field": "hours"})
    reason = reason.strip()
    if not 1 <= len(reason) <= 500:
        raise ApiError(422, "invalid_field", details={"field": "reason"})
    now = clock.now()
    expires_at = now + timedelta(hours=hours)
    cur = await conn.execute(
        "insert into support_access_grants (organization_id, granted_to_user_id,"
        " granted_by_user_id, level, starts_at, expires_at, reason, created_by_user_id,"
        " updated_by_user_id) values (%s, %s, %s, %s, %s, %s, %s, %s, %s) returning id",
        (ctx.org.id, granted_to, ctx.user.id, level, now, expires_at, reason, ctx.user.id,
         ctx.user.id),
    )  # fmt: skip
    row = await cur.fetchone()
    if row is None:  # pragma: no cover - an insert ... returning always returns
        raise RuntimeError("support grant insert returned nothing")
    await log_audit(
        conn,
        ctx,
        "support.granted",
        target=("support_access_grant", row["id"]),
        metadata={
            "granted_to_user_id": str(granted_to),
            "level": level,
            "hours": hours,
            "expires_at": expires_at.isoformat(),
        },
    )
    return row["id"]  # type: ignore[no-any-return]


async def revoke_grant(conn: Connection, ctx: "OrgContext", grant_id: UUID) -> None:
    cur = await conn.execute(
        "select id, revoked_at, expires_at from support_access_grants"
        " where organization_id = %s and id = %s for update",
        (ctx.org.id, grant_id),
    )
    row = await cur.fetchone()
    if row is None:
        raise ApiError(404, "not_found")
    now = clock.now()
    if status_of(row, now) != "active":
        raise ApiError(409, "support_grant_not_active")
    await conn.execute(
        "update support_access_grants set revoked_at = %s, revoked_by_user_id = %s,"
        " updated_by_user_id = %s where organization_id = %s and id = %s",
        (now, ctx.user.id, ctx.user.id, ctx.org.id, grant_id),
    )
    await log_audit(conn, ctx, "support.revoked", target=("support_access_grant", grant_id))


# --- the expiry job -------------------------------------------------------------------------


async def expiry_orgs(db: Database) -> list[UUID]:
    async with db.transaction() as conn:
        cur = await conn.execute("select * from crm_support_expiry_orgs(%s)", (clock.now(),))
        return [row["crm_support_expiry_orgs"] for row in await cur.fetchall()]


async def log_expired(db: Database, org_id: UUID) -> int:
    """Marks the organization's grants that ran out and writes `support.expired` for each."""
    async with system_tx(db, org_id) as conn:
        cur = await conn.execute(
            "update support_access_grants set expired_logged_at = %s"
            " where organization_id = %s and revoked_at is null and expired_logged_at is null"
            " and expires_at <= %s returning id, granted_to_user_id, expires_at",
            (clock.now(), org_id, clock.now()),
        )
        rows = list(await cur.fetchall())
        for row in rows:
            await log_audit_as(
                conn,
                organization_id=org_id,
                actor_user_id=None,
                actor_type="system",
                request_id=None,
                action="support.expired",
                target=("support_access_grant", row["id"]),
                metadata={
                    "granted_to_user_id": str(row["granted_to_user_id"]),
                    "expires_at": row["expires_at"].isoformat(),
                },
            )
    return len(rows)
