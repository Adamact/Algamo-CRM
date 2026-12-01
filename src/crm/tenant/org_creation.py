"""Creating organizations (#28): the platform admin's form and `crm org-create`.

One transaction, scoped to the new organization from the start (its id is picked first):

1. `crm_create_organization` (SECURITY DEFINER; crm_app has no insert policy) inserts the
   organization with `settings.general.template`; the history trigger records "created".
2. The first owner: the platform admin's own owner membership ("Jag blir själv ägare"),
   or an owner invitation whose link is returned once. The CRM sends nothing (R1).
3. `on_organization_created` hooks seed the template (crm.tenant.hooks).
4. `org.created` in the new organization's audit log.

Anything that fails rolls all of it back: no organization without its owner path.
Creating an organization grants the platform admin no access to its data unless they
chose to become its owner.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

import psycopg

from crm.audit.service import log_audit_as
from crm.core.db import Database
from crm.core.errors import ApiError
from crm.core.text import normalize_email
from crm.tenant.hooks import run_organization_created
from crm.tenant.invitations import insert_invitation, invitation_url
from crm.tenant.slug import InvalidSlug, slugify, unique_slug, validate_slug
from crm.tenant.tx import Connection, bootstrap_tx, system_tx, unsafe_cross_org

Kind = Literal["company", "association", "other"]
Locale = Literal["sv", "en"]
Template = Literal["sales_b2b", "sponsorship", "empty"]
KINDS: tuple[str, ...] = ("company", "association", "other")
LOCALES: tuple[str, ...] = ("sv", "en")
TEMPLATES: tuple[str, ...] = ("sales_b2b", "sponsorship", "empty")


@dataclass(frozen=True)
class NewOrganization:
    name: str
    slug: str
    kind: str = "company"
    locale: str = "sv"
    template: str = "empty"
    # The first owner's address (an invitation), unless the admin becomes owner.
    owner_email: str | None = None
    admin_is_owner: bool = False


@dataclass(frozen=True)
class CreatedOrganization:
    id: UUID
    name: str
    slug: str
    kind: str
    default_locale: str
    template: str
    owner_membership: bool
    invitation_id: UUID | None = None
    invitation_email: str | None = None
    invitation_expires_at: datetime | None = None
    # The raw token, shown once; only its hash is stored.
    invitation_token: str | None = None

    def invitation_link(self, base_url: str) -> str | None:
        return invitation_url(base_url, self.invitation_token) if self.invitation_token else None


def _invalid(field: str, code: str = "value_error") -> ApiError:
    return ApiError(422, "validation_error", details={"fields": {field: code}})


def validate_new_organization(spec: NewOrganization, *, by_user: bool) -> NewOrganization:
    """Normalized and checked, or ApiError (422 with field codes; slug codes as the
    org settings use them: slug_invalid, slug_reserved)."""
    name = " ".join(spec.name.split())
    if not 2 <= len(name) <= 100:
        raise _invalid("name", "string_length")
    slug = spec.slug.strip().lower()
    try:
        validate_slug(slug)
    except InvalidSlug as error:
        raise ApiError(422, error.code, details={"field": "slug"}) from None
    if spec.kind not in KINDS:
        raise _invalid("kind", "literal_error")
    if spec.locale not in LOCALES:
        raise _invalid("locale", "literal_error")
    if spec.template not in TEMPLATES:
        raise _invalid("template", "literal_error")
    if spec.admin_is_owner and not by_user:
        raise _invalid("admin_is_owner")
    email = normalize_email(spec.owner_email) if spec.owner_email else None
    valid_email = bool(email) and "@" in email.strip("@")  # type: ignore[operator]
    if not spec.admin_is_owner and not valid_email:
        raise _invalid("owner_email")
    return NewOrganization(
        name=name,
        slug=slug,
        kind=spec.kind,
        locale=spec.locale,
        template=spec.template,
        owner_email=None if spec.admin_is_owner else email,
        admin_is_owner=spec.admin_is_owner,
    )


async def slug_problem(conn: Connection, slug: str) -> str | None:
    """None when a new organization may use the slug, else slug_invalid / slug_reserved /
    slug_taken."""
    try:
        validate_slug(slug)
    except InvalidSlug as error:
        return error.code
    cur = await conn.execute("select crm_slug_exists(%s) as taken", (slug,))
    row = await cur.fetchone()
    return "slug_taken" if row and row["taken"] else None


async def check_slug(db: Database, *, slug: str = "", name: str = "") -> dict[str, Any]:
    """`slug` (or, with `name` only, the slugify suggestion): may a new organization use it?"""
    candidate = slug.strip().lower() or slugify(name)
    async with unsafe_cross_org(db, reason="slug availability for a new organization") as conn:
        problem = await slug_problem(conn, candidate)
    return {"slug": candidate, "available": problem is None, "reason": problem}


async def suggest_slug(db: Database, name: str) -> str:
    """A free slug for `name` (`crm org-create` without --slug)."""
    async with unsafe_cross_org(db, reason="pick a slug for a new organization") as conn:
        return await unique_slug(conn, name)


async def create_organization(
    db: Database,
    spec: NewOrganization,
    *,
    admin_user_id: UUID | None,
    request_id: str | None = None,
) -> CreatedOrganization:
    """Create the organization; `admin_user_id` is the platform admin (None: the system,
    for `crm org-create`)."""
    spec = validate_new_organization(spec, by_user=admin_user_id is not None)
    org_id = uuid.uuid4()
    actor_type = "user" if admin_user_id else "system"
    tx = (
        bootstrap_tx(db, org_id, admin_user_id, "ui")
        if admin_user_id
        else system_tx(db, org_id, "system")
    )
    async with tx as conn:
        if await slug_problem(conn, spec.slug) == "slug_taken":
            raise ApiError(409, "slug_taken", details={"field": "slug"})
        try:
            await conn.execute(
                "select crm_create_organization(%s, %s, %s, %s, %s, %s, %s)",
                (
                    org_id,
                    spec.name,
                    spec.slug,
                    spec.kind,
                    spec.locale,
                    spec.template,
                    admin_user_id,
                ),
            )
        except psycopg.errors.UniqueViolation:
            # Another creation took the slug between the check and the insert.
            raise ApiError(409, "slug_taken", details={"field": "slug"}) from None

        invitation_id: UUID | None = None
        token: str | None = None
        expires_at: datetime | None = None
        if spec.admin_is_owner and admin_user_id:
            await conn.execute(
                "insert into memberships"
                " (organization_id, user_id, role, status, created_by_user_id, updated_by_user_id)"
                " values (%s, %s, 'owner', 'active', %s, %s)",
                (org_id, admin_user_id, admin_user_id, admin_user_id),
            )
        elif spec.owner_email:  # always set here (validate_new_organization)
            invitation_id, token = await insert_invitation(
                conn,
                organization_id=org_id,
                email=spec.owner_email,
                role="owner",
                actor_user_id=admin_user_id,
                actor_type=actor_type,
                request_id=request_id,
            )
            cur = await conn.execute(
                "select expires_at from invitations where id = %s", (invitation_id,)
            )
            row = await cur.fetchone()
            expires_at = row["expires_at"] if row else None

        organization: dict[str, Any] = {
            "id": org_id,
            "name": spec.name,
            "slug": spec.slug,
            "kind": spec.kind,
            "default_locale": spec.locale,
        }
        await run_organization_created(conn, organization, spec.template)
        await log_audit_as(
            conn,
            organization_id=org_id,
            actor_user_id=admin_user_id,
            actor_type=actor_type,
            request_id=request_id,
            action="org.created",
            target=("organization", org_id),
            metadata={
                "template": spec.template,
                "kind": spec.kind,
                "owner": "admin" if spec.admin_is_owner else "invitation",
            },
        )

    return CreatedOrganization(
        id=org_id,
        name=spec.name,
        slug=spec.slug,
        kind=spec.kind,
        default_locale=spec.locale,
        template=spec.template,
        owner_membership=spec.admin_is_owner,
        invitation_id=invitation_id,
        invitation_email=spec.owner_email,
        invitation_expires_at=expires_at,
        invitation_token=token,
    )


async def list_organizations(db: Database) -> list[dict[str, Any]]:
    """Every organization with its active member count; never record data."""
    async with unsafe_cross_org(db, reason="platform admin organization list (#28)") as conn:
        cur = await conn.execute(
            "select id, name, slug, kind, default_locale, created_at, archived_at,"
            " active_members from crm_admin_list_organizations()"
        )
        return await cur.fetchall()


async def organization_by_slug(db: Database, slug: str) -> dict[str, Any] | None:
    """`{id, name}` of the organization with this slug, for operator commands
    (`crm kunder-seed`); None if there is none."""
    async with unsafe_cross_org(
        db, reason="operator command: find an organization by slug"
    ) as conn:
        # RLS hides organizations outside a context; the admin list function sees them all.
        cur = await conn.execute(
            "select id, name from crm_admin_list_organizations() where slug = %s", (slug,)
        )
        row = await cur.fetchone()
    return dict(row) if row else None
