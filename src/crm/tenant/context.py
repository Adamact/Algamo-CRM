"""The organization of a request: `get_org_context`, the dependency of every org-scoped
endpoint (mounted through `crm.tenant.routing.org_router`).

- The organization always comes from the path (`/api/o/{org_slug}/...`); an
  `organization_id` in a body or query string is never trusted.
- Organization and membership are loaded from the database on every request; role and
  status never come from the session, so a role change or deactivation applies to the
  member's next request.
- Support access (#33): a platform admin without a membership works in an organization
  whose owner granted them access (`crm.tenant.support_access`), with a virtual
  membership whose role comes from the grant's level. The grant is re-checked on every
  request; without one the answer is the same 404 as for any stranger.
- An organization being offboarded (#118) is read-only until it is deleted: every
  mutating request gets 409 `org_offboarding` with the date, support sessions included.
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
from crm.auth.deps import CurrentUser, get_settings_dep, require_user
from crm.auth.permissions import Permission, permissions_for
from crm.auth.platform_admin import is_platform_admin
from crm.core import clock
from crm.core.config import Settings
from crm.core.db import Database, get_db
from crm.core.errors import ApiError
from crm.core.logging import org_id_var, request_id_var
from crm.tenant import support_access
from crm.tenant.support_access import SupportSession
from crm.tenant.tx import Connection, org_tx, user_tx

logger = logging.getLogger("crm.tenant")

# memberships.last_seen_at and users.last_active_organization_id are written at most
# this often per membership.
LAST_SEEN_INTERVAL = timedelta(hours=1)

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
# What a support session never gets, even at "Läsa och ändra" (member's permissions).
SUPPORT_WITHHELD: frozenset[Permission] = frozenset({"export", "import"})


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
    # Set when a platform admin works here through a support grant (#33): `membership` is
    # then virtual (its id is the grant's) and transactions carry actor_type 'support'.
    support: SupportSession | None = None

    @property
    def actor_type(self) -> str:
        return "support" if self.support is not None else "user"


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


def _organization(row: dict[str, object]) -> Organization:
    return Organization(
        id=row["id"],  # type: ignore[arg-type]
        name=row["name"],  # type: ignore[arg-type]
        slug=row["slug"],  # type: ignore[arg-type]
        kind=row["kind"],  # type: ignore[arg-type]
        default_locale=row["default_locale"],  # type: ignore[arg-type]
        time_zone=row["time_zone"],  # type: ignore[arg-type]
        currency=str(row["currency"]).strip(),
        accent_color=row["accent_color"],  # type: ignore[arg-type]
        offboarding_scheduled_at=row["offboarding_scheduled_at"]  # type: ignore[arg-type]
        if row["org_status"] == "offboarding"
        else None,
    )


async def _support_context(db: Database, user: CurrentUser, org_slug: str) -> OrgContext | None:
    row = await support_access.find_active_grant(db, user, org_slug)
    if row is None:
        return None
    role = support_access.ROLE_FOR_LEVEL[row["level"]]
    return OrgContext(
        org=_organization(row),
        membership=Membership(
            id=row["grant_id"], role=role, status="active", title=None, last_seen_at=None
        ),
        user=user,
        request_id=request_id_var.get(),
        db=db,
        # No bulk export or import in a support session, whatever the level: the docs
        # promise exports stay closed (docs/security/support-access.md).
        permissions=permissions_for(role) - SUPPORT_WITHHELD,
        support=SupportSession(
            grant_id=row["grant_id"],
            level=row["level"],
            expires_at=row["expires_at"],
            session_started_at=row["session_started_at"],
        ),
    )


async def load_org_context(
    db: Database, user: CurrentUser, org_slug: str, *, platform_admin: bool = False
) -> OrgContext:
    # Only app.user_id is set: RLS shows exactly the organizations the user is a member
    # of, so another organization's slug finds nothing, like an unknown one.
    async with user_tx(db, user.id) as conn:
        cur = await conn.execute(_LOAD, {"user_id": user.id, "slug": org_slug})
        row = await cur.fetchone()
    if row is None:
        # A platform admin's support grant (#33); a membership always wins over one.
        support = await _support_context(db, user, org_slug) if platform_admin else None
        if support is None:
            raise not_found()
        return support
    if row["status"] != "active":
        raise ApiError(403, "membership_deactivated", details={"organization_name": row["name"]})
    return OrgContext(
        org=_organization(row),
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
    settings: Annotated[Settings, Depends(get_settings_dep)],
    background_tasks: BackgroundTasks,
    request: Request,
) -> OrgContext:
    """FastAPI dependency: `ctx: Annotated[OrgContext, Depends(get_org_context)]`."""
    ctx = await load_org_context(
        db, user, org_slug, platform_admin=is_platform_admin(user.id, settings)
    )
    org_id_var.set(str(ctx.org.id))
    # A denied or failed mutating request is then audited inside this organization.
    audit_request = current_audit_request.get()
    if audit_request is not None:
        audit_request.org_id = ctx.org.id
        if ctx.support is not None:
            audit_request.extra["support"] = True
    if ctx.org.offboarding_scheduled_at is not None and request.method not in SAFE_METHODS:
        raise ApiError(
            409,
            "org_offboarding",
            details={"scheduled_at": ctx.org.offboarding_scheduled_at.isoformat()},
        )
    if ctx.support is not None:
        # Before the handler runs, so the session start precedes what it does.
        await support_access.start_session(ctx)
    elif needs_activity_update(ctx.membership, clock.now()):
        background_tasks.add_task(record_activity, ctx)
    return ctx


OrgContextDep = Annotated[OrgContext, Depends(get_org_context)]


async def no_support_session(ctx: OrgContextDep) -> None:
    """Router dependency for routes a support session must never use (a member's own
    mailbox: connecting, syncing, drafts): 403 `support_session_not_allowed`."""
    support_access.refuse_support_session(ctx)


async def member_context(
    conn: Connection, db: Database, org_id: UUID, user_id: UUID
) -> OrgContext | None:
    """A member's context in the organization, as for their own request, for a job that
    works on their behalf (an import, #60; an outreach batch, #144). None unless they are
    an active member."""
    cur = await conn.execute(
        "select o.id, o.name, o.slug, o.kind, o.default_locale, o.time_zone, o.currency,"
        " o.accent_color, m.id as membership_id, m.role, m.status, m.title, m.last_seen_at,"
        " u.email, u.display_name, u.locale"
        " from organizations o"
        " join memberships m on m.organization_id = o.id and m.user_id = %s"
        " join users u on u.id = m.user_id"
        " where o.id = %s",
        (user_id, org_id),
    )
    row = await cur.fetchone()
    if row is None or row["status"] != "active":
        return None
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
        ),
        membership=Membership(
            id=row["membership_id"],
            role=row["role"],
            status=row["status"],
            title=row["title"],
            last_seen_at=row["last_seen_at"],
        ),
        user=CurrentUser(
            id=user_id,
            email=row["email"],
            display_name=row["display_name"],
            locale=row["locale"],
            session_id=UUID(int=0),
        ),
        request_id=None,
        db=db,
        permissions=permissions_for(row["role"]),
    )
