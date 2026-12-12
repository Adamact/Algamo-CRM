"""Who is calling the public API (#135): `Authorization: Bearer algcrm_<prefix>_<secret>`.

1. The key's format is checked; its prefix finds the row through the SECURITY DEFINER
   function `crm_lookup_api_key` (the only look across organizations, and it returns
   only the id, organization, hash, scopes, expiry and revocation).
2. The hash is compared with `hmac.compare_digest`; an unknown prefix is compared against
   a dummy hash, so both fail in the same time.
3. Revoked (or deleted, or its organization archived) and expired keys get 401.
4. The request counts against `public_api` (60 a minute) and `public_api_daily` (5,000 a
   day) for this key; over either: 429 with `Retry-After`.
5. Everything after that runs in `integration_tx`: `app.org_id` is the key's
   organization, crm_app has no BYPASSRLS, so row-level security applies exactly as for
   a member. The organization never comes from the request.
6. Writes (#136) also need the `write` scope (`require_write_key`), and an organization
   being offboarded (#118) is read-only: 409 `org_offboarding`, as in the app.

`last_used_at` is written at most once a minute and is not field history.

Errors are the API's usual `{"error": {"code": ..., "request_id": ...}}` with an English
code: 401 `api_key_required`, `invalid_api_key`, `api_key_revoked`, `api_key_expired`;
403 `insufficient_scope`; 409 `org_offboarding`; 429 `rate_limited`.
"""

import logging
from dataclasses import dataclass, field
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from crm.audit.service import current_request as current_audit_request
from crm.auth.deps import get_settings_dep
from crm.auth.permissions import Permission
from crm.core import clock
from crm.core.config import Settings
from crm.core.db import Database, get_db
from crm.core.errors import ApiError
from crm.core.logging import org_id_var, request_id_var
from crm.public_api import keys
from crm.security import ratelimit
from crm.tenant.context import Organization
from crm.tenant.tx import integration_tx, unsafe_cross_org

logger = logging.getLogger("crm.public_api")

# Shown in the OpenAPI document as the API's security scheme.
bearer = HTTPBearer(
    auto_error=False,
    scheme_name="ApiKey",
    description="An organization's API key: `Authorization: Bearer algcrm_<prefix>_<secret>`.",
)

_DUMMY_HASH = keys.hash_key("algcrm_00000000_" + "0" * keys.SECRET_LENGTH)

# The organization, and the key's name and creator for history and audit (#136).
_ORGANIZATION = """
select o.id, o.name, o.slug, o.kind, o.default_locale, o.time_zone, o.currency,
       o.accent_color, o.status as org_status, o.offboarding_scheduled_at,
       k.name as key_name, k.key_prefix, k.created_by_user_id as key_created_by
from organizations o
join api_keys k on k.organization_id = o.id and k.id = %s
where o.id = %s and o.archived_at is null
"""

_TOUCH = """
update api_keys set last_used_at = now()
where organization_id = %s and id = %s
  and (last_used_at is null or last_used_at < now() - interval '1 minute')
"""


@dataclass(frozen=True)
class ApiKeyInfo:
    """What history and the audit log say about the key that made a change (#136)."""

    name: str
    prefix: str
    created_by_user_id: UUID | None


@dataclass(frozen=True)
class ApiKeyContext:
    """The organization of a public API request and the key that named it.

    Shaped like `crm.tenant.context.OrgContext` where the read-only domain presenters
    look (`org`, `db`, `request_id`), so they serve the API unchanged. There is no user
    and no membership: a key is not a member, and nothing it does is done as a person.
    """

    org: Organization
    key_id: UUID
    scopes: frozenset[str]
    db: Database
    request_id: str | None
    user: None = None
    membership: None = None
    permissions: frozenset[Permission] = field(default_factory=lambda: frozenset({"records.read"}))
    key: ApiKeyInfo | None = None

    @property
    def can_write(self) -> bool:
        return "write" in self.scopes


def unauthorized(code: str) -> ApiError:
    return ApiError(
        401, code, headers={"WWW-Authenticate": 'Bearer realm="api", error="invalid_token"'}
    )


async def _lookup(db: Database, prefix: str) -> dict | None:
    async with unsafe_cross_org(db, reason="public API key lookup (#135)") as conn:
        cur = await conn.execute("select * from crm_lookup_api_key(%s)", (prefix,))
        return await cur.fetchone()


async def _organization(
    db: Database, org_id: UUID, key_id: UUID
) -> tuple[Organization, ApiKeyInfo] | None:
    async with integration_tx(db, org_id) as conn:
        cur = await conn.execute(_ORGANIZATION, (key_id, org_id))
        row = await cur.fetchone()
        if row is not None:
            await conn.execute(_TOUCH, (org_id, key_id))
    if row is None:
        return None
    org = Organization(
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
    )
    return org, ApiKeyInfo(row["key_name"], row["key_prefix"], row["key_created_by"])


async def require_api_key(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    db: Annotated[Database, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings_dep)],
) -> ApiKeyContext:
    """FastAPI dependency of every /api/v1 route."""
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise unauthorized("api_key_required")
    presented = credentials.credentials.strip()
    prefix = keys.parse_prefix(presented)
    if prefix is None:
        raise unauthorized("invalid_api_key")
    await ratelimit.check(request, settings, "public_api_ip")
    row = await _lookup(db, prefix)
    if not keys.matches(presented, row["key_hash"] if row else _DUMMY_HASH) or row is None:
        logger.info("public_api_key_rejected", extra={"reason": "unknown"})
        raise unauthorized("invalid_api_key")
    if row["revoked_at"] is not None:
        logger.info("public_api_key_rejected", extra={"reason": "revoked", "key_id": row["id"]})
        raise unauthorized("api_key_revoked")
    if row["expires_at"] is not None and row["expires_at"] <= clock.now():
        logger.info("public_api_key_rejected", extra={"reason": "expired", "key_id": row["id"]})
        raise unauthorized("api_key_expired")
    scopes = frozenset(row["scopes"])
    if "read" not in scopes:
        raise ApiError(403, "insufficient_scope")
    key_id = str(row["id"])
    for bucket in ("public_api", "public_api_daily"):
        await ratelimit.check(request, settings, bucket, integration_id=key_id)
    found = await _organization(db, row["organization_id"], row["id"])
    if found is None:  # archived between the lookup and now
        raise unauthorized("api_key_revoked")
    org, info = found
    org_id_var.set(str(org.id))
    audit_request = current_audit_request.get()
    if audit_request is not None:
        # A refused or failed write is audited in the key's organization, as the key.
        audit_request.org_id = org.id
        audit_request.extra["api_key"] = audit_key(row["id"], info)
    return ApiKeyContext(
        org=org,
        key_id=row["id"],
        scopes=scopes,
        db=db,
        request_id=request_id_var.get(),
        key=info,
    )


def audit_key(key_id: UUID, info: ApiKeyInfo) -> dict[str, str | None]:
    """The key in an audit row's metadata: never the key itself or its hash."""
    return {
        "id": str(key_id),
        "prefix": info.prefix,
        "name": info.name,
        "created_by_user_id": str(info.created_by_user_id) if info.created_by_user_id else None,
    }


async def require_write_key(
    ctx: Annotated[ApiKeyContext, Depends(require_api_key)],
) -> ApiKeyContext:
    """FastAPI dependency of every /api/v1 write (#136): a "Läsa och skriva" key, and an
    organization that is not being offboarded."""
    if not ctx.can_write:
        raise ApiError(403, "insufficient_scope")
    if ctx.org.offboarding_scheduled_at is not None:
        raise ApiError(
            409,
            "org_offboarding",
            details={"scheduled_at": ctx.org.offboarding_scheduled_at.isoformat()},
        )
    return ctx


ApiKeyContextDep = Annotated[ApiKeyContext, Depends(require_api_key)]
WriteKeyContextDep = Annotated[ApiKeyContext, Depends(require_write_key)]
