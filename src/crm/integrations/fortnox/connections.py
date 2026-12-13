"""The only code that reads and writes an organization's Fortnox connection (#129).

One `integration_connections` row per organization and provider. The tokens are encrypted
with the shared keyring (#108), each bound to its row and column
(`integration_connections:<id>:<column>`), so a ciphertext copied elsewhere cannot be
decrypted. Decrypted tokens go to server code only: never to an API response, a log line
or the audit log. Disconnecting clears both tokens (crypto-shredding) and keeps the row
with its history.

Every function runs in the caller's transaction, which has the organization's context:
RLS shows only that organization's row.
"""

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from uuid import UUID

from crm.core import clock
from crm.integrations.fortnox.oauth import TokenSet
from crm.security.keyring import Keyring, register_encrypted_column
from crm.tenant.tx import Connection

TABLE = "integration_connections"
PROVIDER = "fortnox"
ACCESS = register_encrypted_column(TABLE, "id", "access_token_enc")
REFRESH = register_encrypted_column(TABLE, "id", "refresh_token_enc")

_SELECT = (
    "select id, organization_id, provider, external_tenant_name, external_tenant_id,"
    " access_expires_at, refresh_last_rotated_at, scopes, connected_by_user_id,"
    " connected_at, status, last_error, updated_at from integration_connections"
    " where organization_id = %s and provider = %s and deleted_at is null"
)


@dataclass(frozen=True)
class StoredTokens:
    connection_id: UUID
    access_token: str = field(repr=False)
    refresh_token: str = field(repr=False)
    access_expires_at: datetime
    refresh_last_rotated_at: datetime | None
    status: str


async def get_connection(conn: Connection, org_id: UUID) -> dict[str, Any] | None:
    """The organization's Fortnox connection without its tokens, or None."""
    cur = await conn.execute(_SELECT, (org_id, PROVIDER))
    return await cur.fetchone()


async def save_connected(
    conn: Connection,
    keyring: Keyring,
    *,
    org_id: UUID,
    user_id: UUID,
    tokens: TokenSet,
    tenant_name: str | None,
    tenant_id: str | None,
) -> dict[str, Any]:
    """Store a new connection, or reconnect the existing row, as `active`."""
    now = clock.now()
    existing = await get_connection(conn, org_id)
    connection_id = existing["id"] if existing else uuid.uuid4()
    values = {
        "id": connection_id,
        "org_id": org_id,
        "provider": PROVIDER,
        "access": keyring.encrypt(tokens.access_token, ACCESS.bind(connection_id)),
        "refresh": keyring.encrypt(tokens.refresh_token, REFRESH.bind(connection_id)),
        "expires": tokens.expires_at,
        "now": now,
        "scopes": list(tokens.scopes),
        "tenant_name": tenant_name,
        "tenant_id": tenant_id,
        "user_id": user_id,
    }
    if existing is None:
        await conn.execute(
            "insert into integration_connections"
            " (id, organization_id, provider, status, access_token_enc, refresh_token_enc,"
            "  access_expires_at, refresh_last_rotated_at, scopes, external_tenant_name,"
            "  external_tenant_id, connected_by_user_id, connected_at, created_by_user_id,"
            "  updated_by_user_id)"
            " values (%(id)s, %(org_id)s, %(provider)s, 'active', %(access)s, %(refresh)s,"
            "  %(expires)s, %(now)s, %(scopes)s, %(tenant_name)s, %(tenant_id)s, %(user_id)s,"
            "  %(now)s, %(user_id)s, %(user_id)s)",
            values,
        )
    else:
        await conn.execute(
            "update integration_connections set"
            " status = 'active', last_error = null,"
            " access_token_enc = %(access)s, refresh_token_enc = %(refresh)s,"
            " access_expires_at = %(expires)s, refresh_last_rotated_at = %(now)s,"
            " scopes = %(scopes)s, external_tenant_name = %(tenant_name)s,"
            " external_tenant_id = %(tenant_id)s, connected_by_user_id = %(user_id)s,"
            " connected_at = %(now)s, updated_by_user_id = %(user_id)s"
            " where id = %(id)s",
            values,
        )
    connection = await get_connection(conn, org_id)
    if connection is None:  # pragma: no cover - just written in this transaction
        raise RuntimeError("the connection was not stored")
    return connection


async def read_tokens(
    conn: Connection, keyring: Keyring, org_id: UUID, *, lock: bool = False
) -> StoredTokens | None:
    """The decrypted tokens of a connection that has them (`active` or `auth_failed`), else
    None. KeyringError if a value was tampered with or copied from another row. `lock=True`
    holds the row until the transaction ends: Fortnox refresh tokens are single-use, so only
    one refresh may run at a time (API and worker alike)."""
    query = (
        "select id, access_token_enc, refresh_token_enc, access_expires_at,"
        " refresh_last_rotated_at, status from integration_connections"
        " where organization_id = %s and provider = %s and deleted_at is null"
        " and status <> 'disconnected'"
    )
    if lock:
        query += " for update"
    cur = await conn.execute(query, (org_id, PROVIDER))
    row = await cur.fetchone()
    if row is None:
        return None
    return StoredTokens(
        connection_id=row["id"],
        access_token=keyring.decrypt(row["access_token_enc"], ACCESS.bind(row["id"])),
        refresh_token=keyring.decrypt(row["refresh_token_enc"], REFRESH.bind(row["id"])),
        access_expires_at=row["access_expires_at"],
        refresh_last_rotated_at=row["refresh_last_rotated_at"],
        status=row["status"],
    )


async def store_refreshed(
    conn: Connection, keyring: Keyring, connection_id: UUID, tokens: TokenSet
) -> None:
    """Replace both tokens after a refresh, in the transaction that holds the row lock."""
    await conn.execute(
        "update integration_connections set"
        " access_token_enc = %s, refresh_token_enc = %s, access_expires_at = %s,"
        " refresh_last_rotated_at = %s, status = 'active', last_error = null"
        " where id = %s",
        (
            keyring.encrypt(tokens.access_token, ACCESS.bind(connection_id)),
            keyring.encrypt(tokens.refresh_token, REFRESH.bind(connection_id)),
            tokens.expires_at,
            clock.now(),
            connection_id,
        ),
    )


async def mark_auth_failed(conn: Connection, connection_id: UUID, reason: str) -> bool:
    """`auth_failed` with a reason code; False when it already was (nothing changed)."""
    cur = await conn.execute(
        "update integration_connections set status = 'auth_failed', last_error = %s"
        " where id = %s and status = 'active'",
        (reason, connection_id),
    )
    return cur.rowcount > 0


async def disconnect(conn: Connection, org_id: UUID, user_id: UUID) -> UUID | None:
    """Clear the tokens and set `disconnected`; the connection's id, or None when there was
    nothing to disconnect."""
    cur = await conn.execute(
        "update integration_connections set status = 'disconnected', last_error = null,"
        " access_token_enc = null, refresh_token_enc = null, access_expires_at = null,"
        " updated_by_user_id = %s"
        " where organization_id = %s and provider = %s and deleted_at is null"
        " and status <> 'disconnected' returning id",
        (user_id, org_id, PROVIDER),
    )
    row = await cur.fetchone()
    return row["id"] if row else None
