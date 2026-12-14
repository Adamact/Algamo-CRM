"""The Claude connector's tables (migration 0088): registered clients, authorization
requests waiting on the consent page, grants and the hashes of codes and tokens.

Clients and authorization requests are global (no organization yet). Grants and tokens
are org-scoped under row-level security: callers run inside `mcp_tx` or `org_tx` of the
grant's organization. A code or token is found before any context exists through the
definer function `crm_lookup_mcp_token`, by its hash only.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from mcp.shared.auth import OAuthClientInformationFull
from psycopg.types.json import Jsonb

from crm.mcp import tokens
from crm.security.keyring import Keyring, register_encrypted_column
from crm.tenant.tx import Connection

CLIENT_NAME_MAX = 200

# A confidential client's secret, encrypted (#108) and bound to its client id: the SDK's
# client authentication compares it in clear, so it cannot be a hash.
CLIENT_SECRET = register_encrypted_column(
    "mcp_oauth_clients", "client_id", "client_secret_enc", scope="global"
)

# A grant's last_used_at is written at most this often.
TOUCH_INTERVAL = timedelta(minutes=1)


# --- clients ----------------------------------------------------------------------------


def client_name(info: OAuthClientInformationFull) -> str | None:
    name = (info.client_name or "").strip()
    return name[:CLIENT_NAME_MAX] or None


async def insert_client(
    conn: Connection, info: OAuthClientInformationFull, keyring: Keyring | None
) -> None:
    metadata = info.model_dump(mode="json", exclude={"client_secret"}, exclude_none=True)
    secret_enc = None
    if info.client_secret:
        if keyring is None:
            raise RuntimeError("a confidential client needs the keyring")
        secret_enc = keyring.encrypt(info.client_secret, CLIENT_SECRET.bind(info.client_id))
    await conn.execute(
        "insert into mcp_oauth_clients (client_id, metadata, client_name, client_secret_enc)"
        " values (%s, %s, %s, %s)",
        (info.client_id, Jsonb(metadata), client_name(info), secret_enc),
    )


async def client_row(conn: Connection, client_id: str) -> dict[str, Any] | None:
    cur = await conn.execute(
        "select client_id, metadata, client_name, client_secret_enc"
        " from mcp_oauth_clients where client_id = %s",
        (client_id,),
    )
    return await cur.fetchone()


def client_info(row: dict[str, Any], keyring: Keyring | None) -> OAuthClientInformationFull:
    secret = None
    if row["client_secret_enc"]:
        if keyring is None:
            raise RuntimeError("a confidential client needs the keyring")
        secret = keyring.decrypt(row["client_secret_enc"], CLIENT_SECRET.bind(row["client_id"]))
    return OAuthClientInformationFull.model_validate(
        {**row["metadata"], "client_id": row["client_id"], "client_secret": secret}
    )


# --- authorization requests -------------------------------------------------------------


@dataclass(frozen=True)
class NewRequest:
    client_id: str
    redirect_uri: str
    redirect_uri_provided_explicitly: bool
    code_challenge: str
    state: str | None
    scopes: list[str]
    resource: str | None


async def create_request(conn: Connection, request: NewRequest, now: datetime) -> str:
    """Store a request for the consent page; returns the token of its link."""
    token = tokens.new_token("request")
    await conn.execute(
        "insert into mcp_auth_requests (request_hash, client_id, redirect_uri,"
        " redirect_uri_provided_explicitly, code_challenge, state, scopes, resource,"
        " created_at, expires_at)"
        " values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
        (
            tokens.token_hash(token),
            request.client_id,
            request.redirect_uri,
            request.redirect_uri_provided_explicitly,
            request.code_challenge,
            request.state,
            request.scopes,
            request.resource,
            now,
            now + tokens.REQUEST_TTL,
        ),
    )
    await conn.execute(
        "update mcp_oauth_clients set last_used_at = %s where client_id = %s",
        (now, request.client_id),
    )
    return token


async def open_request(conn: Connection, token: str, now: datetime) -> dict[str, Any] | None:
    """An undecided, unexpired request with its client's name; None otherwise."""
    cur = await conn.execute(
        "select r.id, r.client_id, r.redirect_uri, r.redirect_uri_provided_explicitly,"
        " r.code_challenge, r.state, r.scopes, r.resource, r.expires_at, c.client_name"
        " from mcp_auth_requests r join mcp_oauth_clients c on c.client_id = r.client_id"
        " where r.request_hash = %s and r.decided_at is null and r.expires_at > %s",
        (tokens.token_hash(token), now),
    )
    return await cur.fetchone()


async def decide_request(conn: Connection, request_id: UUID, now: datetime) -> bool:
    """Mark the request decided; False when another tab decided it first (single use)."""
    cur = await conn.execute(
        "update mcp_auth_requests set decided_at = %s"
        " where id = %s and decided_at is null and expires_at > %s returning id",
        (now, request_id, now),
    )
    return await cur.fetchone() is not None


# --- grants -----------------------------------------------------------------------------


async def create_grant(
    conn: Connection,
    *,
    org_id: UUID,
    user_id: UUID,
    client_id: str,
    client_name: str,
    scopes: list[str],
) -> UUID:
    cur = await conn.execute(
        "insert into mcp_grants (organization_id, user_id, client_id, client_name, scopes,"
        " updated_by_user_id) values (%s, %s, %s, %s, %s, %s) returning id",
        (org_id, user_id, client_id, client_name[:CLIENT_NAME_MAX], scopes, user_id),
    )
    row = await cur.fetchone()
    if row is None:
        raise RuntimeError("insert into mcp_grants returned no row")
    return UUID(str(row["id"]))


async def list_grants(
    conn: Connection, org_id: UUID, *, user_id: UUID | None = None
) -> list[dict[str, Any]]:
    """Active grants of the organization (of one member with `user_id`), newest first."""
    cur = await conn.execute(
        "select g.id, g.user_id, u.display_name as user_name, g.client_id, g.client_name,"
        " g.scopes, g.created_at, g.last_used_at, g.revoked_at, g.revoke_reason"
        " from mcp_grants g join users u on u.id = g.user_id"
        " where g.organization_id = %(org)s and g.revoked_at is null"
        " and (%(user)s::uuid is null or g.user_id = %(user)s)"
        " order by g.created_at desc, g.id",
        {"org": org_id, "user": user_id},
    )
    return list(await cur.fetchall())


async def get_grant(conn: Connection, org_id: UUID, grant_id: UUID) -> dict[str, Any] | None:
    cur = await conn.execute(
        "select g.id, g.user_id, u.display_name as user_name, g.client_id, g.client_name,"
        " g.scopes, g.created_at, g.last_used_at, g.revoked_at, g.revoke_reason"
        " from mcp_grants g join users u on u.id = g.user_id"
        " where g.organization_id = %s and g.id = %s",
        (org_id, grant_id),
    )
    return await cur.fetchone()


async def revoke_grants(
    conn: Connection,
    org_id: UUID,
    *,
    reason: str,
    by_user_id: UUID | None,
    grant_id: UUID | None = None,
) -> list[dict[str, Any]]:
    """Revoke one active grant (`grant_id`) or all of the organization's, delete their codes
    and tokens, and return the grants revoked (none when already revoked)."""
    cur = await conn.execute(
        "update mcp_grants set revoked_at = now(), revoke_reason = %(reason)s,"
        " revoked_by_user_id = %(by)s, updated_by_user_id = %(by)s"
        " where organization_id = %(org)s and revoked_at is null"
        " and (%(grant)s::uuid is null or id = %(grant)s)"
        " returning id, user_id, client_name, scopes",
        {"org": org_id, "grant": grant_id, "reason": reason, "by": by_user_id},
    )
    revoked = list(await cur.fetchall())
    if revoked:
        await conn.execute(
            "delete from mcp_tokens where organization_id = %s and grant_id = any(%s)",
            (org_id, [row["id"] for row in revoked]),
        )
    return revoked


async def touch_grant(conn: Connection, grant_id: UUID, now: datetime) -> None:
    await conn.execute(
        "update mcp_grants set last_used_at = %s"
        " where id = %s and (last_used_at is null or last_used_at < %s)",
        (now, grant_id, now - TOUCH_INTERVAL),
    )


async def member_role(conn: Connection, org_id: UUID, user_id: UUID) -> str | None:
    """The member's role when they are an active member with an active account."""
    cur = await conn.execute(
        "select m.role from memberships m join users u on u.id = m.user_id"
        " where m.organization_id = %s and m.user_id = %s and m.status = 'active'"
        " and u.is_active",
        (org_id, user_id),
    )
    row = await cur.fetchone()
    return None if row is None else str(row["role"])


# --- codes and tokens -------------------------------------------------------------------


@dataclass(frozen=True)
class CodeFields:
    code_challenge: str
    redirect_uri: str
    redirect_uri_provided_explicitly: bool


async def insert_token(
    conn: Connection,
    *,
    org_id: UUID,
    grant_id: UUID,
    kind: tokens.Kind,
    scopes: list[str],
    expires_at: datetime,
    resource: str | None,
    code: CodeFields | None = None,
) -> str:
    token = tokens.new_token(kind)
    await conn.execute(
        "insert into mcp_tokens (token_hash, organization_id, grant_id, kind, scopes,"
        " expires_at, resource, code_challenge, redirect_uri,"
        " redirect_uri_provided_explicitly)"
        " values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
        (
            tokens.token_hash(token),
            org_id,
            grant_id,
            kind,
            scopes,
            expires_at,
            resource,
            code.code_challenge if code else None,
            code.redirect_uri if code else None,
            code.redirect_uri_provided_explicitly if code else None,
        ),
    )
    return token


async def lookup(conn: Connection, token: str) -> dict[str, Any] | None:
    """A code or token by its hash, before any organization context (definer function)."""
    cur = await conn.execute("select * from crm_lookup_mcp_token(%s)", (tokens.token_hash(token),))
    return await cur.fetchone()


async def mark_used(conn: Connection, token: str, now: datetime) -> bool:
    """Use a code or refresh token once; False when it was used already."""
    cur = await conn.execute(
        "update mcp_tokens set used_at = %s where token_hash = %s and used_at is null"
        " returning token_hash",
        (now, tokens.token_hash(token)),
    )
    return await cur.fetchone() is not None
