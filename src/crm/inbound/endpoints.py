"""Inkommande formulär endpoints (#123): the admin's settings rows and their secrets.

The secret is 32 random bytes (URL-safe base64, 43 characters), shown once when the
endpoint is created or the secret is renewed. The server must compute the HMAC, so it is
stored encrypted with the shared Fernet keyring (#108), bound to its row and column, and
never returned again, logged or written to the history. "Skapa ny hemlighet" keeps the old
secret valid for `ROTATION_GRACE` so the website can switch without losing submissions.

Leads go to the endpoint's "Ansvarig". If that person has left the organization (or can no
longer edit records), leads go to the organization's first admin, and the settings page
says "Ansvarig har lämnat organisationen - välj en ny" (with an en dash).
"""

import secrets
import uuid
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from crm.audit.service import log_audit
from crm.auth.permissions import permissions_for
from crm.core import clock
from crm.core.db import Database
from crm.core.errors import ApiError
from crm.kunder import deals
from crm.security.keyring import Keyring, register_encrypted_column
from crm.tenant.context import OrgContext
from crm.tenant.scoped import update_scoped
from crm.tenant.tx import Connection

TABLE = "inbound_endpoints"
SECRET = register_encrypted_column(TABLE, "id", "secret_enc")
PREVIOUS_SECRET = register_encrypted_column(TABLE, "id", "previous_secret_enc")
SECRET_BYTES = 32
ROTATION_GRACE = timedelta(hours=24)
DEFAULT_STAGE_KEY = "new_lead"
EDITABLE = ("name", "target_pipeline_id", "target_stage_id", "default_owner_user_id", "is_active")
NAME_LIMIT = 100
# The public path the website posts to.
PATH = "/api/inbound/forms/{id}"


def new_secret() -> str:
    return secrets.token_urlsafe(SECRET_BYTES)


def invalid(field: str, reason: str = "invalid") -> ApiError:
    return ApiError(422, "invalid_field", details={"field": field, "reason": reason})


def _name(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise invalid("name", "required")
    name = " ".join(value.split())
    if len(name) > NAME_LIMIT:
        raise invalid("name", "too_long")
    return name


async def _stage_for(
    conn: Connection, ctx: OrgContext, pipeline_id: UUID, stage_id: UUID | None
) -> UUID:
    """The given open stage of the pipeline, else its "Ny lead" stage, else its first open
    stage."""
    if stage_id is not None:
        stage = await deals.stage_row(conn, ctx, stage_id)
        if stage["pipeline_id"] != pipeline_id:
            raise invalid("target_stage_id", "other_pipeline")
        if stage["category"] != "open":
            raise invalid("target_stage_id", "not_open")
        return UUID(str(stage["id"]))
    cur = await conn.execute(
        "select s.id from pipeline_stages s join pipelines p"
        " on p.id = s.pipeline_id and p.organization_id = s.organization_id"
        " where s.organization_id = %s and s.pipeline_id = %s and s.deleted_at is null"
        " and p.deleted_at is null and s.category = 'open'"
        " order by (s.key = %s) desc, s.position limit 1",
        (ctx.org.id, pipeline_id, DEFAULT_STAGE_KEY),
    )
    row = await cur.fetchone()
    if row is None:
        raise invalid("target_pipeline_id", "not_found")
    return UUID(str(row["id"]))


async def can_own_leads(conn: Connection, org_id: UUID, user_id: UUID | None) -> bool:
    """An active member who may edit records."""
    if user_id is None:
        return False
    cur = await conn.execute(
        "select role from memberships where organization_id = %s and user_id = %s"
        " and status = 'active'",
        (org_id, user_id),
    )
    row = await cur.fetchone()
    return row is not None and "records.write" in permissions_for(row["role"])


async def first_admin(conn: Connection, org_id: UUID) -> UUID | None:
    cur = await conn.execute(
        "select user_id from memberships where organization_id = %s and status = 'active'"
        " and role in ('admin', 'owner') order by (role = 'admin') desc, created_at, user_id"
        " limit 1",
        (org_id,),
    )
    row = await cur.fetchone()
    return row["user_id"] if row else None


async def lead_owner(conn: Connection, org_id: UUID, endpoint: dict[str, Any]) -> UUID | None:
    """Who new leads go to: the endpoint's Ansvarig, else the first admin."""
    owner = endpoint.get("default_owner_user_id")
    if await can_own_leads(conn, org_id, owner):
        return owner  # type: ignore[no-any-return]
    return await first_admin(conn, org_id)


async def _owner(conn: Connection, ctx: OrgContext, value: Any) -> UUID | None:
    if value is None:
        return None
    if not await can_own_leads(conn, ctx.org.id, value):
        raise invalid("default_owner_user_id", "not_an_active_member")
    return value  # type: ignore[no-any-return]


_SELECT = (
    "select * from inbound_endpoints where organization_id = %s and id = %s and deleted_at is null"
)
_SELECT_FOR_UPDATE = _SELECT + " for update"


async def endpoint_org(db: Database, endpoint_id: UUID) -> UUID | None:
    """The organization of an active endpoint, before any organization context exists: the
    public handler's only lookup outside row-level security (`crm_inbound_endpoint_org`,
    a definer function that returns nothing else)."""
    async with db.transaction() as conn:
        cur = await conn.execute("select crm_inbound_endpoint_org(%s) as org_id", (endpoint_id,))
        row = await cur.fetchone()
    return row["org_id"] if row else None


async def get_endpoint(
    conn: Connection, org_id: UUID, endpoint_id: UUID, *, for_update: bool = False
) -> dict[str, Any] | None:
    query = _SELECT_FOR_UPDATE if for_update else _SELECT
    cur = await conn.execute(query, (org_id, endpoint_id))
    row = await cur.fetchone()
    return dict(row) if row else None


async def list_endpoints(conn: Connection, ctx: OrgContext) -> list[dict[str, Any]]:
    cur = await conn.execute(
        "select * from inbound_endpoints where organization_id = %s and deleted_at is null"
        " order by name, id",
        (ctx.org.id,),
    )
    return [dict(row) for row in await cur.fetchall()]


async def create_endpoint(
    conn: Connection, ctx: OrgContext, keyring: Keyring, values: dict[str, Any]
) -> tuple[dict[str, Any], str]:
    """The new endpoint and its secret (the only time the secret leaves the server)."""
    name = _name(values.get("name"))
    pipeline_id = values.get("target_pipeline_id")
    if pipeline_id is None:
        raise invalid("target_pipeline_id", "required")
    stage_id = await _stage_for(conn, ctx, pipeline_id, values.get("target_stage_id"))
    owner = await _owner(conn, ctx, values.get("default_owner_user_id", ctx.user.id))
    endpoint_id = uuid.uuid4()
    secret = new_secret()
    cur = await conn.execute(
        "insert into inbound_endpoints (id, organization_id, name, secret_enc,"
        " target_pipeline_id, target_stage_id, default_owner_user_id, is_active,"
        " created_by_user_id, updated_by_user_id)"
        " values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) returning *",
        (
            endpoint_id,
            ctx.org.id,
            name,
            keyring.encrypt(secret, SECRET.bind(endpoint_id)),
            pipeline_id,
            stage_id,
            owner,
            bool(values.get("is_active", True)),
            ctx.user.id,
            ctx.user.id,
        ),
    )
    row = await cur.fetchone()
    assert row is not None  # noqa: S101 - insert ... returning always returns the row
    await log_audit(
        conn,
        ctx,
        "inbound.endpoint_created",
        target=("inbound_endpoint", endpoint_id),
        metadata={"endpoint_id": str(endpoint_id)},
    )
    return dict(row), secret


async def update_endpoint(
    conn: Connection, ctx: OrgContext, endpoint_id: UUID, values: dict[str, Any]
) -> dict[str, Any]:
    current = await get_endpoint(conn, ctx.org.id, endpoint_id, for_update=True)
    if current is None:
        raise ApiError(404, "not_found")
    patch: dict[str, Any] = {}
    if "name" in values:
        patch["name"] = _name(values["name"])
    if "is_active" in values:
        if not isinstance(values["is_active"], bool):
            raise invalid("is_active")
        patch["is_active"] = values["is_active"]
    if "default_owner_user_id" in values:
        patch["default_owner_user_id"] = await _owner(conn, ctx, values["default_owner_user_id"])
    if "target_pipeline_id" in values or "target_stage_id" in values:
        pipeline_id = values.get("target_pipeline_id") or current["target_pipeline_id"]
        if pipeline_id is None:
            raise invalid("target_pipeline_id", "required")
        stage_id = values.get("target_stage_id")
        if stage_id is None and pipeline_id == current["target_pipeline_id"]:
            stage_id = current["target_stage_id"]
        patch["target_pipeline_id"] = pipeline_id
        patch["target_stage_id"] = await _stage_for(conn, ctx, pipeline_id, stage_id)
    changed = sorted(k for k, v in patch.items() if current.get(k) != v)
    if not changed:
        return current
    row = await update_scoped(conn, ctx, TABLE, endpoint_id, {k: patch[k] for k in changed})
    if row is None:
        raise ApiError(404, "not_found")
    await log_audit(
        conn,
        ctx,
        "inbound.endpoint_updated",
        target=("inbound_endpoint", endpoint_id),
        metadata={"endpoint_id": str(endpoint_id), "fields": changed},
    )
    return dict(row)


async def rotate_secret(
    conn: Connection, ctx: OrgContext, keyring: Keyring, endpoint_id: UUID
) -> tuple[dict[str, Any], str]:
    """A new secret; the current one stays valid for `ROTATION_GRACE` (an older previous
    secret ends now)."""
    current = await get_endpoint(conn, ctx.org.id, endpoint_id, for_update=True)
    if current is None:
        raise ApiError(404, "not_found")
    old = keyring.decrypt(current["secret_enc"], SECRET.bind(endpoint_id))
    secret = new_secret()
    expires = clock.now() + ROTATION_GRACE
    cur = await conn.execute(
        "update inbound_endpoints set secret_enc = %s, previous_secret_enc = %s,"
        " previous_secret_expires_at = %s, updated_by_user_id = %s"
        " where organization_id = %s and id = %s returning *",
        (
            keyring.encrypt(secret, SECRET.bind(endpoint_id)),
            keyring.encrypt(old, PREVIOUS_SECRET.bind(endpoint_id)),
            expires,
            ctx.user.id,
            ctx.org.id,
            endpoint_id,
        ),
    )
    row = await cur.fetchone()
    assert row is not None  # noqa: S101 - locked above
    await log_audit(
        conn,
        ctx,
        "inbound.secret_rotated",
        target=("inbound_endpoint", endpoint_id),
        metadata={"endpoint_id": str(endpoint_id), "previous_valid_until": expires.isoformat()},
    )
    return dict(row), secret


def valid_secrets(endpoint: dict[str, Any], keyring: Keyring, now: datetime) -> list[str]:
    """The secrets a request may be signed with right now."""
    endpoint_id = endpoint["id"]
    found = [keyring.decrypt(endpoint["secret_enc"], SECRET.bind(endpoint_id))]
    expires = endpoint.get("previous_secret_expires_at")
    if endpoint.get("previous_secret_enc") and expires is not None and now < expires:
        found.append(
            keyring.decrypt(endpoint["previous_secret_enc"], PREVIOUS_SECRET.bind(endpoint_id))
        )
    return found


def url_for(base_url: str, endpoint_id: UUID) -> str:
    return base_url.rstrip("/") + PATH.format(id=endpoint_id)


async def present(
    conn: Connection, ctx: OrgContext, row: dict[str, Any], base_url: str
) -> dict[str, Any]:
    """What the settings page shows: never a secret."""
    owner = row["default_owner_user_id"]
    expires = row["previous_secret_expires_at"]
    return {
        "id": str(row["id"]),
        "name": row["name"],
        "url": url_for(base_url, row["id"]),
        "target_pipeline_id": str(row["target_pipeline_id"]),
        "target_stage_id": str(row["target_stage_id"]),
        "default_owner_user_id": str(owner) if owner else None,
        "owner_left": owner is not None and not await can_own_leads(conn, ctx.org.id, owner),
        "is_active": row["is_active"],
        "previous_secret_valid_until": (
            expires.isoformat() if expires is not None and expires > clock.now() else None
        ),
        "created_at": row["created_at"].isoformat(),
        "updated_at": row["updated_at"].isoformat(),
    }
