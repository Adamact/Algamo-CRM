"""Webhook endpoints (#137): the admin's subscriptions and their secrets.

The secret is 32 random bytes (URL-safe base64), shown once when the endpoint is created
and never returned again, logged or written to the history. It is stored encrypted with
the shared Fernet keyring (#108), bound to its row and column, because the worker signs
each delivery with it.

Creating an endpoint needs the admin's GDPR confirmation ("data leaves Älgamo CRM for a
recipient the organization answers for"); who confirmed it and when are kept on the row
and in its history. The URL is checked against SSRF (crm.webhooks.ssrf) when it is saved
and again at every delivery.
"""

import secrets
import uuid
from typing import Any
from uuid import UUID

from crm.audit.service import log_audit
from crm.core import clock
from crm.core.errors import ApiError
from crm.entities.registry import REGISTRY, EntityType, FieldSpec
from crm.security.keyring import Keyring, register_encrypted_column
from crm.tenant.context import OrgContext
from crm.tenant.scoped import update_scoped
from crm.tenant.tx import Connection
from crm.webhooks import outbox, ssrf

TABLE = "webhook_endpoints"
ENTITY = "webhook_endpoint"
SECRET = register_encrypted_column(TABLE, "id", "secret_enc")
SECRET_BYTES = 32
NAME_LIMIT = 100
DELIVERY_PAGE = 50


_F = "fields.webhook_endpoint"
REGISTRY.register(
    EntityType(
        entity_type=ENTITY,
        table=TABLE,
        label_key="entities.webhook_endpoint",
        display_sql="name",
        href_template="/o/{org_slug}/settings/webhooks",
        fields={
            "name": FieldSpec(f"{_F}.name", "text"),
            "url": FieldSpec(f"{_F}.url", "text"),
            "event_types": FieldSpec(f"{_F}.event_types", "text"),
            "is_active": FieldSpec(f"{_F}.is_active", "boolean"),
            "disabled_reason": FieldSpec(
                f"{_F}.disabled_reason", "select", ("consecutive_failures", "manual")
            ),
            "gdpr_confirmed_by_user_id": FieldSpec(f"{_F}.gdpr_confirmed_by", "user"),
            "gdpr_confirmed_at": FieldSpec(f"{_F}.gdpr_confirmed_at", "text"),
        },
        soft_deletable=True,
    )
)


def new_secret() -> str:
    return "whsec_" + secrets.token_urlsafe(SECRET_BYTES)


def invalid(field: str, reason: str = "invalid") -> ApiError:
    return ApiError(422, "invalid_field", details={"field": field, "reason": reason})


def _name(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise invalid("name", "required")
    name = " ".join(value.split())
    if len(name) > NAME_LIMIT:
        raise invalid("name", "too_long")
    return name


def _event_types(value: Any) -> list[str]:
    if not isinstance(value, list) or not value:
        raise invalid("event_types", "required")
    unknown = [v for v in value if v not in outbox.EVENT_TYPES]
    if unknown:
        raise invalid("event_types", "unknown")
    # Catalog order, no duplicates.
    return [t for t in outbox.EVENT_TYPES if t in value]


async def _url(value: Any, resolve: ssrf.Resolver) -> str:
    if not isinstance(value, str) or not value.strip():
        raise invalid("url", "required")
    url = value.strip()
    try:
        await ssrf.check(url, resolve)
    except ssrf.UnsafeUrl as error:
        raise invalid("url", error.reason) from None
    return url


_SELECT = (
    "select * from webhook_endpoints where organization_id = %s and id = %s and deleted_at is null"
)
_SELECT_FOR_UPDATE = _SELECT + " for update"


async def get_endpoint(
    conn: Connection, org_id: UUID, endpoint_id: UUID, *, for_update: bool = False
) -> dict[str, Any] | None:
    cur = await conn.execute(_SELECT_FOR_UPDATE if for_update else _SELECT, (org_id, endpoint_id))
    row = await cur.fetchone()
    return dict(row) if row else None


async def _endpoint(conn: Connection, ctx: OrgContext, endpoint_id: UUID) -> dict[str, Any]:
    row = await get_endpoint(conn, ctx.org.id, endpoint_id, for_update=True)
    if row is None:
        raise ApiError(404, "not_found")
    return row


async def list_endpoints(conn: Connection, ctx: OrgContext) -> list[dict[str, Any]]:
    cur = await conn.execute(
        "select * from webhook_endpoints where organization_id = %s and deleted_at is null"
        " order by name, id",
        (ctx.org.id,),
    )
    return [dict(row) for row in await cur.fetchall()]


async def create_endpoint(
    conn: Connection,
    ctx: OrgContext,
    keyring: Keyring,
    values: dict[str, Any],
    resolve: ssrf.Resolver = ssrf.system_resolver,
) -> tuple[dict[str, Any], str]:
    """The new endpoint and its secret (the only time the secret leaves the server)."""
    if values.get("gdpr_confirmed") is not True:
        raise invalid("gdpr_confirmed", "required")
    name = _name(values.get("name"))
    url = await _url(values.get("url"), resolve)
    event_types = _event_types(values.get("event_types"))
    endpoint_id = uuid.uuid4()
    secret = new_secret()
    cur = await conn.execute(
        "insert into webhook_endpoints (id, organization_id, name, url, secret_enc,"
        " event_types, gdpr_confirmed_by_user_id, gdpr_confirmed_at, created_by_user_id,"
        " updated_by_user_id) values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) returning *",
        (
            endpoint_id,
            ctx.org.id,
            name,
            url,
            keyring.encrypt(secret, SECRET.bind(endpoint_id)),
            event_types,
            ctx.user.id,
            clock.now(),
            ctx.user.id,
            ctx.user.id,
        ),
    )
    row = await cur.fetchone()
    assert row is not None  # noqa: S101 - insert ... returning always returns the row
    await log_audit(
        conn,
        ctx,
        "webhook.created",
        target=(ENTITY, endpoint_id),
        metadata={"endpoint_id": str(endpoint_id), "gdpr_confirmed": True},
    )
    return dict(row), secret


async def update_endpoint(
    conn: Connection,
    ctx: OrgContext,
    endpoint_id: UUID,
    values: dict[str, Any],
    resolve: ssrf.Resolver = ssrf.system_resolver,
) -> dict[str, Any]:
    current = await _endpoint(conn, ctx, endpoint_id)
    patch: dict[str, Any] = {}
    if "name" in values:
        patch["name"] = _name(values["name"])
    if "url" in values:
        patch["url"] = await _url(values["url"], resolve)
    if "event_types" in values:
        patch["event_types"] = _event_types(values["event_types"])
    if "is_active" in values:
        if not isinstance(values["is_active"], bool):
            raise invalid("is_active")
        patch["is_active"] = values["is_active"]
        if values["is_active"]:
            # Turning it on again starts the failure count over.
            patch["disabled_reason"] = None
            patch["consecutive_failures"] = 0
        else:
            patch["disabled_reason"] = "manual"
    changed = sorted(k for k, v in patch.items() if current.get(k) != v)
    if not changed:
        return current
    row = await update_scoped(conn, ctx, TABLE, endpoint_id, {k: patch[k] for k in changed})
    if row is None:
        raise ApiError(404, "not_found")
    action = "webhook.updated"
    if "is_active" in changed:
        action = "webhook.enabled" if patch["is_active"] else "webhook.disabled"
    await log_audit(
        conn,
        ctx,
        action,
        target=(ENTITY, endpoint_id),
        metadata={"endpoint_id": str(endpoint_id), "fields": changed},
    )
    return dict(row)


async def delete_endpoint(conn: Connection, ctx: OrgContext, endpoint_id: UUID) -> None:
    """Soft delete; deliveries not yet sent stop (the dispatcher skips deleted endpoints)."""
    await _endpoint(conn, ctx, endpoint_id)
    await conn.execute(
        "update webhook_endpoints set deleted_at = now(), deleted_by_user_id = %s,"
        " updated_by_user_id = %s where organization_id = %s and id = %s",
        (ctx.user.id, ctx.user.id, ctx.org.id, endpoint_id),
    )
    await log_audit(
        conn,
        ctx,
        "webhook.deleted",
        target=(ENTITY, endpoint_id),
        metadata={"endpoint_id": str(endpoint_id)},
    )


async def send_test(conn: Connection, ctx: OrgContext, endpoint_id: UUID) -> UUID:
    """Queue a `ping` event for the endpoint (also when it is inactive: the admin asked)."""
    await _endpoint(conn, ctx, endpoint_id)
    payload = {
        "id": outbox.event_id(),
        "type": outbox.PING,
        "occurred_at": clock.now().isoformat(),
        "organization_id": str(ctx.org.id),
        "actor": {"type": "user", "name": ctx.user.display_name},
        "data": {"object": None, "changes": {}},
    }
    delivery_id = await outbox.enqueue(conn, ctx.org.id, endpoint_id, payload)
    await log_audit(
        conn,
        ctx,
        "webhook.tested",
        target=(ENTITY, endpoint_id),
        metadata={"endpoint_id": str(endpoint_id)},
    )
    return delivery_id


async def list_deliveries(
    conn: Connection, ctx: OrgContext, endpoint_id: UUID
) -> list[dict[str, Any]]:
    await _endpoint(conn, ctx, endpoint_id)
    cur = await conn.execute(
        "select id, event_id, event_type, entity_type, entity_id, attempt, status,"
        " next_attempt_at, response_status, response_snippet, created_at, delivered_at"
        " from webhook_deliveries where organization_id = %s and endpoint_id = %s"
        " order by created_at desc, id limit %s",
        (ctx.org.id, endpoint_id, DELIVERY_PAGE),
    )
    return [dict(row) for row in await cur.fetchall()]


async def retry_delivery(conn: Connection, ctx: OrgContext, delivery_id: UUID) -> dict[str, Any]:
    """ "Försök igen": a failed or dead delivery is due now again, with its attempts kept.
    A delivery whose payload the retention has cleared cannot be sent again."""
    cur = await conn.execute(
        "select d.* from webhook_deliveries d join webhook_endpoints e"
        " on e.organization_id = d.organization_id and e.id = d.endpoint_id"
        " where d.organization_id = %s and d.id = %s and e.deleted_at is null for update of d",
        (ctx.org.id, delivery_id),
    )
    row = await cur.fetchone()
    if row is None:
        raise ApiError(404, "not_found")
    if row["status"] not in ("failed", "dead") or row["payload"] is None:
        raise ApiError(409, "not_retryable", details={"status": row["status"]})
    cur = await conn.execute(
        "update webhook_deliveries set status = 'pending', next_attempt_at = now()"
        " where organization_id = %s and id = %s returning *",
        (ctx.org.id, delivery_id),
    )
    updated = await cur.fetchone()
    assert updated is not None  # noqa: S101 - locked above
    await log_audit(
        conn,
        ctx,
        "webhook.delivery_retried",
        target=(ENTITY, row["endpoint_id"]),
        metadata={"endpoint_id": str(row["endpoint_id"]), "delivery_id": str(delivery_id)},
    )
    return dict(updated)


def present(row: dict[str, Any]) -> dict[str, Any]:
    """What the settings page shows: never the secret."""
    return {
        "id": str(row["id"]),
        "name": row["name"],
        "url": row["url"],
        "event_types": list(row["event_types"]),
        "is_active": row["is_active"],
        "disabled_reason": row["disabled_reason"],
        "consecutive_failures": row["consecutive_failures"],
        "gdpr_confirmed_at": row["gdpr_confirmed_at"].isoformat(),
        "created_at": row["created_at"].isoformat(),
        "updated_at": row["updated_at"].isoformat(),
    }


def present_delivery(row: dict[str, Any]) -> dict[str, Any]:
    def iso(value: Any) -> str | None:
        return value.isoformat() if value is not None else None

    return {
        "id": str(row["id"]),
        "event_id": f"evt_{row['event_id'].hex}",
        "event_type": row["event_type"],
        "entity_type": row["entity_type"],
        "entity_id": str(row["entity_id"]) if row["entity_id"] else None,
        "attempt": row["attempt"],
        "status": row["status"],
        "next_attempt_at": iso(row["next_attempt_at"]),
        "response_status": row["response_status"],
        "response_snippet": row["response_snippet"],
        "created_at": iso(row["created_at"]),
        "delivered_at": iso(row["delivered_at"]),
    }
