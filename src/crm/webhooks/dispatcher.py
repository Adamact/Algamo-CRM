"""The webhook dispatcher (#137): signs and posts due deliveries.

Every minute the worker finds the organizations with a delivery due
(`crm_webhook_due_orgs`, ids only) and, per organization:

1. claims up to `BATCH` due deliveries in one short transaction (`FOR UPDATE SKIP LOCKED`,
   so two workers never take the same row) and leases them for `LEASE`, so a worker that
   dies mid-batch leaves them due again later;
2. posts each one **outside** any transaction: the URL is checked against SSRF again and
   the request goes to the checked address (crm.webhooks.ssrf), with a 10 s timeout and
   no redirects;
3. records the outcome in its own transaction.

A 2xx answer is a success. Anything else (or no answer) is retried after 1 min, 5 min,
30 min, 2 h, 6 h, 12 h and 24 h, then the delivery is `dead`. Every failed attempt adds one
to the endpoint's `consecutive_failures` and a success resets it; at
`AUTO_DISABLE_AFTER` the endpoint is turned off and the organization's admins get the
in-app notice "Webhooken {namn} har inaktiverats efter upprepade fel" (never an email, R1).
Deliveries of a deleted or inactive endpoint are not sent (a `ping` the admin asked for
is, also to an inactive endpoint).
"""

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

import httpx

from crm.audit.service import log_audit_as
from crm.core import clock
from crm.core.db import Database
from crm.notifications.service import NewNotification, notify
from crm.security.keyring import Keyring
from crm.tenant.tx import Connection, system_tx
from crm.webhooks import outbox, signing, ssrf
from crm.webhooks.endpoints import SECRET

logger = logging.getLogger(__name__)

BATCH = 50
LEASE = timedelta(minutes=5)
TIMEOUT_SECONDS = 10.0
SNIPPET = 500
RETRY_AFTER: tuple[timedelta, ...] = (
    timedelta(minutes=1),
    timedelta(minutes=5),
    timedelta(minutes=30),
    timedelta(hours=2),
    timedelta(hours=6),
    timedelta(hours=12),
    timedelta(hours=24),
)
MAX_ATTEMPTS = len(RETRY_AFTER) + 1
AUTO_DISABLE_AFTER = 20

Client = Callable[[], httpx.AsyncClient]


def default_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=TIMEOUT_SECONDS, follow_redirects=False)


@dataclass(frozen=True)
class Outcome:
    ok: bool
    status: int | None
    snippet: str | None


async def _claim(db: Database, org_id: UUID, now: datetime) -> list[dict[str, Any]]:
    async with system_tx(db, org_id) as conn:
        cur = await conn.execute(
            "select d.*, e.url, e.secret_enc, e.is_active, e.deleted_at as endpoint_deleted_at"
            " from webhook_deliveries d join webhook_endpoints e"
            " on e.organization_id = d.organization_id and e.id = d.endpoint_id"
            " where d.organization_id = %s and d.status in ('pending', 'failed')"
            " and d.next_attempt_at <= %s"
            " order by d.next_attempt_at, d.id limit %s for update of d skip locked",
            (org_id, now, BATCH),
        )
        rows = [dict(row) for row in await cur.fetchall()]
        if rows:
            await conn.execute(
                "update webhook_deliveries set next_attempt_at = %s"
                " where organization_id = %s and id = any(%s)",
                (now + LEASE, org_id, [r["id"] for r in rows]),
            )
    return rows


async def post(
    row: dict[str, Any],
    keyring: Keyring,
    client: httpx.AsyncClient,
    resolve: ssrf.Resolver = ssrf.system_resolver,
) -> Outcome:
    """Send one delivery; never raises for the receiver's or the network's failures."""
    try:
        target = await ssrf.check(row["url"], resolve)
    except ssrf.UnsafeUrl as error:
        return Outcome(False, None, f"blocked: {error.reason}")
    secret = keyring.decrypt(row["secret_enc"], SECRET.bind(row["endpoint_id"]))
    payload = row["payload"]
    body = signing.body_bytes(payload)
    headers = signing.headers(secret, int(time.time()), body, payload["id"], payload["type"])
    headers["Host"] = target.host
    try:
        response = await client.post(
            ssrf.connect_url(target),
            content=body,
            headers=headers,
            extensions={"sni_hostname": target.host},
        )
    except httpx.HTTPError as error:
        return Outcome(False, None, f"{type(error).__name__}"[:SNIPPET])
    snippet = response.text[:SNIPPET] if response.content else None
    return Outcome(200 <= response.status_code < 300, response.status_code, snippet)


async def _notify_admins(conn: Connection, org_id: UUID, endpoint_id: UUID) -> None:
    cur = await conn.execute(
        "select user_id from memberships where organization_id = %s and status = 'active'"
        " and role in ('owner', 'admin')",
        (org_id,),
    )
    for row in await cur.fetchall():
        await notify(
            conn,
            org_id,
            NewNotification(
                recipient_user_id=row["user_id"],
                type="webhook_disabled",
                link_path="/settings/webhooks",
                entity=("webhook_endpoint", endpoint_id),
                dedupe_key=f"webhook_disabled:{endpoint_id}:{clock.now().date().isoformat()}",
            ),
        )


async def _record(
    db: Database, org_id: UUID, row: dict[str, Any], outcome: Outcome, now: datetime
) -> str:
    attempt = row["attempt"] + 1
    if outcome.ok:
        status, next_at = "succeeded", None
    elif attempt >= MAX_ATTEMPTS:
        status, next_at = "dead", None
    else:
        status, next_at = "failed", now + RETRY_AFTER[attempt - 1]
    async with system_tx(db, org_id) as conn:
        await conn.execute(
            "update webhook_deliveries set status = %s, attempt = %s, next_attempt_at = %s,"
            " response_status = %s, response_snippet = %s, delivered_at = %s"
            " where organization_id = %s and id = %s",
            (
                status,
                attempt,
                next_at,
                outcome.status,
                outcome.snippet,
                now if outcome.ok else None,
                org_id,
                row["id"],
            ),
        )
        if row["event_type"] == outbox.PING and not row["is_active"]:
            return status  # a test of an inactive endpoint does not count either way
        if outcome.ok:
            await conn.execute(
                "update webhook_endpoints set consecutive_failures = 0"
                " where organization_id = %s and id = %s and consecutive_failures <> 0",
                (org_id, row["endpoint_id"]),
            )
            return status
        cur = await conn.execute(
            "update webhook_endpoints set consecutive_failures = consecutive_failures + 1"
            " where organization_id = %s and id = %s returning consecutive_failures, is_active",
            (org_id, row["endpoint_id"]),
        )
        endpoint = await cur.fetchone()
        if (
            endpoint
            and endpoint["is_active"]
            and endpoint["consecutive_failures"] >= (AUTO_DISABLE_AFTER)
        ):
            await conn.execute(
                "update webhook_endpoints set is_active = false,"
                " disabled_reason = 'consecutive_failures'"
                " where organization_id = %s and id = %s",
                (org_id, row["endpoint_id"]),
            )
            await log_audit_as(
                conn,
                organization_id=org_id,
                actor_user_id=None,
                actor_type="system",
                request_id=None,
                action="webhook.auto_disabled",
                target=("webhook_endpoint", row["endpoint_id"]),
                metadata={
                    "endpoint_id": str(row["endpoint_id"]),
                    "consecutive_failures": endpoint["consecutive_failures"],
                },
            )
            await _notify_admins(conn, org_id, row["endpoint_id"])
    return status


async def _drop(db: Database, org_id: UUID, row: dict[str, Any], reason: str) -> None:
    async with system_tx(db, org_id) as conn:
        await conn.execute(
            "update webhook_deliveries set status = 'dead', next_attempt_at = null,"
            " response_snippet = %s where organization_id = %s and id = %s",
            (reason, org_id, row["id"]),
        )


async def dispatch_org(
    db: Database,
    org_id: UUID,
    keyring: Keyring,
    *,
    now: datetime | None = None,
    client: Client = default_client,
    resolve: ssrf.Resolver = ssrf.system_resolver,
) -> dict[str, int]:
    at = now or clock.now()
    counts = {"succeeded": 0, "failed": 0, "dead": 0, "dropped": 0}
    rows = await _claim(db, org_id, at)
    if not rows:
        return counts
    async with client() as http:
        for row in rows:
            if row["endpoint_deleted_at"] is not None:
                await _drop(db, org_id, row, "endpoint deleted")
                counts["dropped"] += 1
                continue
            if not row["is_active"] and row["event_type"] != outbox.PING:
                await _drop(db, org_id, row, "endpoint inactive")
                counts["dropped"] += 1
                continue
            if row["payload"] is None:
                await _drop(db, org_id, row, "payload purged")
                counts["dropped"] += 1
                continue
            outcome = await post(row, keyring, http, resolve)
            status = await _record(db, org_id, row, outcome, at)
            counts[status] += 1
    return counts


async def run_dispatch(
    db: Database,
    keyring: Keyring,
    *,
    now: datetime | None = None,
    client: Client = default_client,
    resolve: ssrf.Resolver = ssrf.system_resolver,
) -> dict[str, int]:
    at = now or clock.now()
    async with db.transaction() as conn:
        cur = await conn.execute("select org_id from crm_webhook_due_orgs(%s) as org_id", (at,))
        org_ids = [row["org_id"] for row in await cur.fetchall()]
    totals = {"organizations": len(org_ids), "succeeded": 0, "failed": 0, "dead": 0}
    for org_id in org_ids:
        try:
            counts = await dispatch_org(db, org_id, keyring, now=at, client=client, resolve=resolve)
        except Exception:
            # One organization's trouble (a key rotated away) must not stop the others.
            logger.exception("webhook dispatch failed for an organization")
            continue
        for key in ("succeeded", "failed", "dead"):
            totals[key] += counts[key]
    return totals
