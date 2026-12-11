"""The organization of a request: `get_org_context`, the dependency of every org-scoped
endpoint (mounted through `crm.tenant.routing.org_router`).

- The organization always comes from the path (`/api/o/{org_slug}/...`); an
  `organization_id` in a body or query string is never trusted.
- Organization and membership are loaded from the database on every request; role and
  status never come from the session, so a role change or deactivation applies to the
  member's next request.
- An organization being offboarded (#118) is read-only until it is deleted: every
  mutating request gets 409 `org_offboarding` with the date.
- Unknown slug, archived organization or no membership: 404 `not_found` (the same body
  either way, so the existence of an organization is not revealed). Deactivated
  membership: 403 `membership_deactivated` with the organization's name.
"""

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Annotated
from uuid import UUID

from fastapi import BackgroundTasks, Depends, Request

from crm.audit.service import current_request as current_audit_request
from crm.auth.deps import CurrentUser, require_user
from crm.auth.permissions import Permission, permissions_for
from crm.core import clock
from crm.core.db import Database, get_db
from crm.core.errors import ApiError
from crm.core.logging import org_id_var, request_id_var
from crm.tenant.tx import org_tx, user_tx

logger = logging.getLogger("crm.tenant")

# memberships.last_seen_at and users.last_active_organization_id are written at most
# this often per membership.
LAST_SEEN_INTERVAL = timedelta(hours=1)

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


@dataclass(frozen=True)
class Organization:
    id: UUID
    name: str
    slug: str
    kind: str
    default_locale: str
    time_zone: str
    currency: str
    accent_color: str
    # Offboarding (#118): read-only until this date, then deleted.
    offboarding_scheduled_at: datetime | None = None


@dataclass(frozen=True)
class Membership:
    id: UUID
    role: str
    status: str
    title: str | None
    last_seen_at: datetime | None


@dataclass(frozen=True)
class OrgContext:
    """Who works in which organization in this request, and what they may do."""

    org: Organization
    membership: Membership
    user: CurrentUser
    request_id: str | None
    db: Database
    # From the membership role (crm.auth.permissions); never from the session.
    permissions: frozenset[Permission]


_LOAD = """
select o.id, o.name, o.slug, o.kind, o.default_locale, o.time_zone, o.currency,
       o.accent_color, o.status as org_status, o.offboarding_scheduled_at,
       m.id as membership_id, m.role, m.status, m.title, m.last_seen_at
from organizations o
join memberships m on m.organization_id = o.id and m.user_id = %(user_id)s
where o.slug = %(slug)s and o.archived_at is null
"""


def not_found() -> ApiError:
    return ApiError(404, "not_found")


async def load_org_context(db: Database, user: CurrentUser, org_slug: str) -> OrgContext:
    # Only app.user_id is set: RLS shows exactly the organizations the user is a member
    # of, so another organization's slug finds nothing, like an unknown one.
    async with user_tx(db, user.id) as conn:
        cur = await conn.execute(_LOAD, {"user_id": user.id, "slug": org_slug})
        row = await cur.fetchone()
    if row is None:
        raise not_found()
    if row["status"] != "active":
        raise ApiError(403, "membership_deactivated", details={"organization_name": row["name"]})
    return OrgContext(
        org=Organization(
            id=row["id"],
            name=row["name"],
            slug=row["slug"],
            kind=row["kind"],
            default_locale=row["default_locale"],
            time_zone=row["time_zone"],
            currency=str(row["currency"]).strip(),
            accent_color=row["accent_color"],
            offboarding_scheduled_at=row["offboarding_scheduled_at"]
            if row["org_status"] == "offboarding"
            else None,
        ),
        membership=Membership(
            id=row["membership_id"],
            role=row["role"],
            status=row["status"],
            title=row["title"],
            last_seen_at=row["last_seen_at"],
        ),
        user=user,
        request_id=request_id_var.get(),
        db=db,
        permissions=permissions_for(row["role"]),
    )


async def record_activity(ctx: OrgContext) -> None:
    """Runs after the response, in its own transaction. A failure is only logged."""
    try:
        await _record_activity(ctx)
    except Exception:
        logger.warning("could not record membership activity", exc_info=True)


async def _record_activity(ctx: OrgContext) -> None:
    async with org_tx(ctx, source="ui", audit=False) as conn:
        await conn.execute(
            "update memberships set last_seen_at = %s where id = %s and organization_id = %s",
            (clock.now(), ctx.membership.id, ctx.org.id),
        )
        await conn.execute(
            "update users set last_active_organization_id = %s where id = %s",
            (ctx.org.id, ctx.user.id),
        )


def needs_activity_update(membership: Membership, now: datetime) -> bool:
    return membership.last_seen_at is None or now - membership.last_seen_at >= LAST_SEEN_INTERVAL


async def get_org_context(
    org_slug: str,
    user: Annotated[CurrentUser, Depends(require_user)],
    db: Annotated[Database, Depends(get_db)],
    background_tasks: BackgroundTasks,
    request: Request,
) -> OrgContext:
    """FastAPI dependency: `ctx: Annotated[OrgContext, Depends(get_org_context)]`."""
    ctx = await load_org_context(db, user, org_slug)
    org_id_var.set(str(ctx.org.id))
    # A denied or failed mutating request is then audited inside this organization.
    audit_request = current_audit_request.get()
    if audit_request is not None:
        audit_request.org_id = ctx.org.id
    if ctx.org.offboarding_scheduled_at is not None and request.method not in SAFE_METHODS:
        raise ApiError(
            409,
            "org_offboarding",
            details={"scheduled_at": ctx.org.offboarding_scheduled_at.isoformat()},
        )
    if needs_activity_update(ctx.membership, clock.now()):
        background_tasks.add_task(record_activity, ctx)
    return ctx


OrgContextDep = Annotated[OrgContext, Depends(get_org_context)]
