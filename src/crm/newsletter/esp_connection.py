"""The organization's email-marketing service connection and its segments (#141).

The admin connects the organization's own ESP account (Brevo, crm.esp) with a restricted
API key and names the audience list; the sync (crm.newsletter.esp_sync) keeps that list
and one list per segment in line with the newsletter audience. The key is encrypted with
the shared keyring (#108), bound to its row and column, never returned by an endpoint,
never logged and never in the history: the history and the settings page show its last
four characters ("…ab12").

"Koppla från" clears the key and the sync's bookkeeping (`esp_contact_links`); the lists
in the ESP stay. A segment is a shared people view (#43); deleting one is a soft delete,
and the sync then takes its members off the segment's list (the list itself stays).
"""

import uuid
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from crm.audit.service import log_audit
from crm.core import clock
from crm.core.errors import ApiError
from crm.entities.registry import REGISTRY, EntityType, FieldSpec
from crm.esp import PROVIDERS
from crm.security.keyring import Keyring, register_encrypted_column
from crm.tenant.context import OrgContext
from crm.tenant.scoped import insert_scoped, update_scoped
from crm.tenant.tx import Connection

TABLE = "esp_connections"
ENTITY = "esp_connection"
SEGMENTS = "newsletter_segments"
SEGMENT = "newsletter_segment"
API_KEY = register_encrypted_column(TABLE, "id", "api_key_enc")
KEY_LIMIT = 200
LIST_ID_LIMIT = 64
NAME_LIMIT = 100
LIST_NAME_LIMIT = 200
STATUSES = ("active", "error", "disconnected")

_F = "fields.esp_connection"
REGISTRY.register(
    EntityType(
        entity_type=ENTITY,
        table=TABLE,
        label_key="entities.esp_connection",
        display_sql="provider",
        href_template="/o/{org_slug}/settings/newsletter-esp",
        fields={
            "provider": FieldSpec(f"{_F}.provider", "select", PROVIDERS),
            "api_key_hint": FieldSpec(f"{_F}.api_key", "text"),
            "audience_list_id": FieldSpec(f"{_F}.audience_list_id", "text"),
            "audience_list_name": FieldSpec(f"{_F}.audience_list_name", "text"),
            "status": FieldSpec(f"{_F}.status", "select", STATUSES),
            "connected_by_user_id": FieldSpec(f"{_F}.connected_by", "user"),
            "connected_at": FieldSpec(f"{_F}.connected_at", "text"),
        },
    )
)

_S = "fields.newsletter_segment"
REGISTRY.register(
    EntityType(
        entity_type=SEGMENT,
        table=SEGMENTS,
        label_key="entities.newsletter_segment",
        display_sql="name",
        href_template="/o/{org_slug}/settings/newsletter-esp",
        fields={
            "name": FieldSpec(f"{_S}.name", "text"),
            "saved_view_id": FieldSpec(f"{_S}.saved_view", "relation", relation_to="saved_view"),
            "esp_list_id": FieldSpec(f"{_S}.esp_list_id", "text"),
            "is_active": FieldSpec(f"{_S}.is_active", "boolean"),
        },
        soft_deletable=True,
    )
)


def invalid(field: str, reason: str = "invalid") -> ApiError:
    return ApiError(422, "invalid_field", details={"field": field, "reason": reason})


def key_hint(api_key: str) -> str:
    return "…" + api_key[-4:]


def clean_key(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise invalid("api_key", "required")
    key = value.strip()
    if len(key) > KEY_LIMIT or any(ch.isspace() for ch in key):
        raise invalid("api_key")
    return key


def clean_list_id(value: Any) -> str:
    text = str(value).strip() if isinstance(value, (str, int)) else ""
    if not text or len(text) > LIST_ID_LIMIT:
        raise invalid("audience_list_id")
    return text


def clean_list_name(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise invalid("audience_list_name", "required")
    name = " ".join(value.split())
    if len(name) > LIST_NAME_LIMIT:
        raise invalid("audience_list_name", "too_long")
    return name


# -- the connection ------------------------------------------------------------------------


_CONNECTION = "select * from esp_connections where organization_id = %s and deleted_at is null"
_CONNECTION_FOR_UPDATE = _CONNECTION + " for update"


async def get_connection(
    conn: Connection, org_id: UUID, *, for_update: bool = False
) -> dict[str, Any] | None:
    cur = await conn.execute(_CONNECTION_FOR_UPDATE if for_update else _CONNECTION, (org_id,))
    row = await cur.fetchone()
    return dict(row) if row else None


def is_connected(row: dict[str, Any] | None) -> bool:
    return row is not None and row["status"] != "disconnected"


def decrypt_key(keyring: Keyring, row: dict[str, Any]) -> str:
    return keyring.decrypt(row["api_key_enc"], API_KEY.bind(row["id"]))


async def save_connection(
    conn: Connection,
    ctx: OrgContext,
    keyring: Keyring,
    *,
    provider: str,
    api_key: str,
    audience_list_id: str,
    audience_list_name: str | None,
) -> dict[str, Any]:
    """Connect, or change the key or the list of a connection. The caller has already
    checked the key against the ESP and resolved the list."""
    if provider not in PROVIDERS:
        raise invalid("provider")
    current = await get_connection(conn, ctx.org.id, for_update=True)
    now = clock.now()
    values: dict[str, Any] = {
        "provider": provider,
        "api_key_hint": key_hint(api_key),
        "audience_list_id": audience_list_id,
        "audience_list_name": audience_list_name,
        "status": "active",
        "last_error": None,
        "consecutive_failures": 0,
        # The next minute's cron syncs the new setup.
        "sync_requested_at": now,
    }
    if current is None:
        # The id first: the key is bound to it, and an active row always has its key.
        connection_id = uuid.uuid4()
        cur = await conn.execute(
            "insert into esp_connections (id, organization_id, provider, api_key_enc,"
            " api_key_hint, audience_list_id, audience_list_name, sync_requested_at,"
            " connected_by_user_id, connected_at, created_by_user_id, updated_by_user_id)"
            " values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) returning *",
            (
                connection_id,
                ctx.org.id,
                provider,
                keyring.encrypt(api_key, API_KEY.bind(connection_id)),
                values["api_key_hint"],
                audience_list_id,
                audience_list_name,
                now,
                ctx.user.id,
                now,
                ctx.user.id,
                ctx.user.id,
            ),
        )
        row = await cur.fetchone()
        assert row is not None  # noqa: S101 - insert ... returning
        await log_audit(
            conn,
            ctx,
            "esp.connected",
            target=(ENTITY, connection_id),
            metadata={"provider": provider},
        )
        return dict(row)

    connection_id = current["id"]
    reconnect = current["status"] == "disconnected"
    key_changed = reconnect or decrypt_key(keyring, current) != api_key
    if reconnect:
        values |= {"connected_by_user_id": ctx.user.id, "connected_at": now}
    if key_changed:
        values["api_key_enc"] = keyring.encrypt(api_key, API_KEY.bind(connection_id))
    changed = sorted(
        k
        for k in ("provider", "api_key_hint", "audience_list_id", "audience_list_name")
        if current.get(k) != values[k]
    )
    row = await update_scoped(conn, ctx, TABLE, connection_id, values)
    assert row is not None  # noqa: S101 - locked above
    if reconnect:
        await log_audit(
            conn,
            ctx,
            "esp.connected",
            target=(ENTITY, connection_id),
            metadata={"provider": provider},
        )
    else:
        await log_audit(
            conn,
            ctx,
            "esp.updated",
            target=(ENTITY, connection_id),
            metadata={"fields": changed, "key_changed": key_changed},
        )
    return dict(row)


async def disconnect(conn: Connection, ctx: OrgContext) -> int:
    """ "Koppla från": the key is wiped and the sync stops. The bookkeeping of what the CRM
    put in the ESP goes too, addresses included; returns how many erased contacts were
    still to be deleted in the ESP (the admin is told to delete them there)."""
    current = await get_connection(conn, ctx.org.id, for_update=True)
    if not is_connected(current):
        raise ApiError(404, "not_found")
    assert current is not None  # noqa: S101 - is_connected
    cur = await conn.execute(
        "delete from esp_contact_links where organization_id = %s returning person_id",
        (ctx.org.id,),
    )
    pending_erasures = sum(1 for row in await cur.fetchall() if row["person_id"] is None)
    await update_scoped(
        conn,
        ctx,
        TABLE,
        current["id"],
        {
            "status": "disconnected",
            "api_key_enc": None,
            "last_error": None,
            "sync_requested_at": None,
            "consecutive_failures": 0,
            # The webhook stops being accepted (#142); registering again makes a new token.
            "webhook_token_hash": None,
            "webhook_id": None,
            "webhook_registered_at": None,
        },
    )
    await log_audit(
        conn,
        ctx,
        "esp.disconnected",
        target=(ENTITY, current["id"]),
        metadata={"pending_erasures": pending_erasures},
    )
    return pending_erasures


async def request_sync(conn: Connection, org_id: UUID) -> None:
    """Have the next minute's cron sync the organization (a withdrawal, a suppression, an
    erasure, "Synka nu"). In the caller's transaction; nothing when not connected."""
    await conn.execute(
        "update esp_connections set sync_requested_at = coalesce(sync_requested_at, now())"
        " where organization_id = %s and status <> 'disconnected' and deleted_at is null",
        (org_id,),
    )


WEBHOOK_SILENCE = timedelta(days=30)


def webhook_warning(row: dict[str, Any], now: datetime) -> bool:
    """ "Webhooks verkar inte komma fram" (#142): in the last 30 days a reconciliation
    found an opt-out no webhook had delivered, and no webhook arrived in that time."""
    missed = row.get("reconcile_missed_at")
    last = row.get("last_webhook_at")
    if missed is None or missed < now - WEBHOOK_SILENCE:
        return False
    return last is None or last < now - WEBHOOK_SILENCE


def present(row: dict[str, Any] | None) -> dict[str, Any] | None:
    """What the settings page shows: never the key, only its hint."""
    if not is_connected(row):
        return None
    assert row is not None  # noqa: S101 - is_connected

    def iso(value: Any) -> str | None:
        return value.isoformat() if value is not None else None

    return {
        "provider": row["provider"],
        "api_key_hint": row["api_key_hint"],
        "audience_list_id": row["audience_list_id"],
        "audience_list_name": row["audience_list_name"],
        "status": row["status"],
        "last_error": row["last_error"],
        "last_sync_at": iso(row["last_sync_at"]),
        "last_sync_result": row["last_sync_result"],
        "sync_requested": row["sync_requested_at"] is not None,
        "connected_at": iso(row["connected_at"]),
        # #142: the webhook (never its token) and the nightly reconciliation.
        "webhook_registered": row.get("webhook_registered_at") is not None,
        "webhook_registered_at": iso(row.get("webhook_registered_at")),
        "last_webhook_at": iso(row.get("last_webhook_at")),
        "last_reconciled_at": iso(row.get("last_reconciled_at")),
        "last_reconcile_result": row.get("last_reconcile_result"),
        "webhook_warning": webhook_warning(row, clock.now()),
    }


# -- segments -------------------------------------------------------------------------------


def _name(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise invalid("name", "required")
    name = " ".join(value.split())
    if len(name) > NAME_LIMIT:
        raise invalid("name", "too_long")
    return name


async def _check_view(conn: Connection, org_id: UUID, value: Any) -> UUID:
    """A live, shared people view of the organization: a private view belongs to one
    member and would change the list behind everyone's back."""
    try:
        view_id = UUID(str(value))
    except ValueError:
        raise invalid("saved_view_id") from None
    cur = await conn.execute(
        "select object_type, visibility from saved_views"
        " where organization_id = %s and id = %s and deleted_at is null",
        (org_id, view_id),
    )
    view = await cur.fetchone()
    if view is None:
        raise invalid("saved_view_id", "not_found")
    if view["object_type"] != "person":
        raise invalid("saved_view_id", "not_people")
    if view["visibility"] != "organization":
        raise invalid("saved_view_id", "private")
    return view_id


async def _name_taken(
    conn: Connection, org_id: UUID, name: str, except_id: UUID | None = None
) -> bool:
    cur = await conn.execute(
        "select 1 from newsletter_segments where organization_id = %s and deleted_at is null"
        " and lower(name) = lower(%s) and id is distinct from %s",
        (org_id, name, except_id),
    )
    return await cur.fetchone() is not None


async def list_segments(conn: Connection, org_id: UUID) -> list[dict[str, Any]]:
    cur = await conn.execute(
        "select s.*, v.name as saved_view_name from newsletter_segments s"
        " left join saved_views v on v.organization_id = s.organization_id"
        " and v.id = s.saved_view_id and v.deleted_at is null"
        " where s.organization_id = %s and s.deleted_at is null order by s.name, s.id",
        (org_id,),
    )
    return [dict(row) for row in await cur.fetchall()]


async def _segment(conn: Connection, org_id: UUID, segment_id: UUID) -> dict[str, Any]:
    cur = await conn.execute(
        "select * from newsletter_segments where organization_id = %s and id = %s"
        " and deleted_at is null for update",
        (org_id, segment_id),
    )
    row = await cur.fetchone()
    if row is None:
        raise ApiError(404, "not_found")
    return dict(row)


async def create_segment(
    conn: Connection, ctx: OrgContext, values: dict[str, Any]
) -> dict[str, Any]:
    name = _name(values.get("name"))
    view_id = await _check_view(conn, ctx.org.id, values.get("saved_view_id"))
    if await _name_taken(conn, ctx.org.id, name):
        raise invalid("name", "taken")
    row = await insert_scoped(conn, ctx, SEGMENTS, {"name": name, "saved_view_id": view_id})
    await request_sync(conn, ctx.org.id)
    await log_audit(
        conn,
        ctx,
        "esp.segment_created",
        target=(SEGMENT, row["id"]),
        metadata={"segment_id": str(row["id"])},
    )
    return dict(row)


async def update_segment(
    conn: Connection, ctx: OrgContext, segment_id: UUID, values: dict[str, Any]
) -> dict[str, Any]:
    current = await _segment(conn, ctx.org.id, segment_id)
    patch: dict[str, Any] = {}
    if "name" in values:
        patch["name"] = _name(values["name"])
        if await _name_taken(conn, ctx.org.id, patch["name"], segment_id):
            raise invalid("name", "taken")
    if "saved_view_id" in values:
        patch["saved_view_id"] = await _check_view(conn, ctx.org.id, values["saved_view_id"])
    if "is_active" in values:
        if not isinstance(values["is_active"], bool):
            raise invalid("is_active")
        patch["is_active"] = values["is_active"]
    changed = sorted(k for k, v in patch.items() if current.get(k) != v)
    if not changed:
        return current
    row = await update_scoped(conn, ctx, SEGMENTS, segment_id, {k: patch[k] for k in changed})
    assert row is not None  # noqa: S101 - locked above
    await request_sync(conn, ctx.org.id)
    await log_audit(
        conn,
        ctx,
        "esp.segment_updated",
        target=(SEGMENT, segment_id),
        metadata={"segment_id": str(segment_id), "fields": changed},
    )
    return dict(row)


async def delete_segment(conn: Connection, ctx: OrgContext, segment_id: UUID) -> None:
    """Soft delete: the next sync takes its members off the segment's ESP list."""
    await _segment(conn, ctx.org.id, segment_id)
    await conn.execute(
        "update newsletter_segments set deleted_at = now(), deleted_by_user_id = %s,"
        " updated_by_user_id = %s where organization_id = %s and id = %s",
        (ctx.user.id, ctx.user.id, ctx.org.id, segment_id),
    )
    await request_sync(conn, ctx.org.id)
    await log_audit(
        conn,
        ctx,
        "esp.segment_deleted",
        target=(SEGMENT, segment_id),
        metadata={"segment_id": str(segment_id)},
    )


def present_segment(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "name": row["name"],
        "saved_view_id": str(row["saved_view_id"]),
        "saved_view_name": row.get("saved_view_name"),
        "esp_list_id": row["esp_list_id"],
        "is_active": row["is_active"],
        "created_at": row["created_at"].isoformat(),
        "updated_at": row["updated_at"].isoformat(),
    }
