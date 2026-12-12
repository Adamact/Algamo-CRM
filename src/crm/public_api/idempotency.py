"""Idempotency keys for the public API's POST requests (#136).

A client that may retry a POST (a timeout, a dropped connection) sends a key of its own
choosing in `Idempotency-Key` (1 to 255 visible ASCII characters, e.g. a UUID). Within 24
hours, the same key of the same API key:

- with the same request (method, path and JSON body, hashed) returns the stored response
  again, with `Idempotent-Replayed: true`, and changes nothing;
- with another request returns 422 `idempotency_key_reused`.

The key is stored in `api_idempotency_keys` in the transaction of the write itself
(`claim` before the write, `store` after it), so a write that fails leaves no key behind
and a retry runs again. Two concurrent requests with one key: the second waits on the
unique index until the first commits, then replays its response. Keys are per API key:
another key, or another organization, never sees them (RLS and the explicit filters).

Rows older than 24 hours are deleted by the daily `api_housekeeping` job; an expired key
that has not been purged yet is treated as unused.
"""

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from psycopg import errors
from psycopg.types.json import Jsonb

from crm.core.db import Database
from crm.core.errors import ApiError
from crm.tenant.tx import Connection, system_tx

HEADER = "Idempotency-Key"
REPLAYED_HEADER = "Idempotent-Replayed"
TTL_HOURS = 24
_KEY = re.compile(r"^[\x21-\x7E]{1,255}$")


@dataclass(frozen=True)
class Replay:
    """The stored response of an earlier request with the same key."""

    status: int
    body: dict[str, Any] | None


def request_hash(method: str, path: str, body: Any) -> bytes:
    """SHA-256 of the method, the path and the canonical JSON body."""
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(f"{method}\n{path}\n{canonical}".encode()).digest()


def check_key(key: str) -> str:
    if not _KEY.fullmatch(key):
        raise ApiError(422, "invalid_idempotency_key")
    return key


_FREE_EXPIRED = """
delete from api_idempotency_keys
where organization_id = %(org)s and api_key_id = %(api_key)s and idempotency_key = %(key)s
  and created_at < now() - make_interval(hours => %(ttl)s)
"""

_INSERT = """
insert into api_idempotency_keys (organization_id, api_key_id, idempotency_key, request_hash)
values (%(org)s, %(api_key)s, %(key)s, %(hash)s)
"""

_STORED = """
select request_hash, response_status, response_body from api_idempotency_keys
where organization_id = %(org)s and api_key_id = %(api_key)s and idempotency_key = %(key)s
"""


async def claim(
    conn: Connection, org_id: UUID, api_key_id: UUID, key: str, hashed: bytes
) -> Replay | None:
    """Reserve `key` for this request in the write's transaction. None: go ahead and
    write (then `store` the response). A Replay: answer with it and write nothing."""
    params = {"org": org_id, "api_key": api_key_id, "key": key, "hash": hashed, "ttl": TTL_HOURS}
    await conn.execute(_FREE_EXPIRED, params)
    try:
        async with conn.transaction():  # a savepoint: a duplicate key must not end the tx
            await conn.execute(_INSERT, params)
    except errors.UniqueViolation:
        pass
    else:
        return None
    cur = await conn.execute(_STORED, params)
    row = await cur.fetchone()
    if row is None:  # removed between the insert and now (the purge): not worth a retry
        raise ApiError(409, "idempotency_key_in_use")
    if bytes(row["request_hash"]) != hashed:
        raise ApiError(422, "idempotency_key_reused")
    if row["response_status"] is None:  # cannot be seen from another transaction
        raise ApiError(409, "idempotency_key_in_use")
    return Replay(row["response_status"], row["response_body"])


async def store(
    conn: Connection,
    org_id: UUID,
    api_key_id: UUID,
    key: str,
    status: int,
    body: dict[str, Any] | None,
) -> None:
    await conn.execute(
        "update api_idempotency_keys set response_status = %s, response_body = %s"
        " where organization_id = %s and api_key_id = %s and idempotency_key = %s",
        (status, Jsonb(body) if body is not None else None, org_id, api_key_id, key),
    )


# --- the purge (api_housekeeping) ------------------------------------------------------


async def purge_org(conn: Connection, org_id: UUID) -> int:
    """Delete one organization's keys older than 24 hours; returns how many."""
    cur = await conn.execute(
        "delete from api_idempotency_keys where organization_id = %s"
        " and created_at < now() - make_interval(hours => %s) returning id",
        (org_id, TTL_HOURS),
    )
    return len(await cur.fetchall())


async def purge_one(db: Database, org_id: UUID) -> int:
    async with system_tx(db, org_id) as conn:
        return await purge_org(conn, org_id)


async def purge_all(db: Database, now: datetime | None = None) -> dict[str, int]:
    """Every organization with expired keys, each in its own transaction. The
    organizations come from a definer function that returns ids only."""
    async with db.transaction() as conn:
        cur = await conn.execute(
            "select org_id from crm_api_idempotency_purge_orgs("
            " coalesce(%s::timestamptz, now()) - make_interval(hours => %s)) as org_id",
            (now, TTL_HOURS),
        )
        org_ids = [row["org_id"] for row in await cur.fetchall()]
    purged = 0
    for org_id in org_ids:
        purged += await purge_one(db, org_id)
    return {"organizations": len(org_ids), "purged": purged}
