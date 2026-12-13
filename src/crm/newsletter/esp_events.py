"""ESP webhooks and the nightly reconciliation (#142).

The organization's ESP posts what happened to a contact: an unsubscribe, a hard bounce,
a spam complaint or a list addition (Brevo's sign of a confirmed double opt-in). The
public endpoint (crm.api.webhooks_esp) stores each event once (`esp_webhook_events`,
idempotent on `(connection_id, event_key)`) with the address's suppression hash only, and
enqueues `esp_webhook_process` with the address in the job's arguments. `process_event`
applies it as the system ("Nyhetsbrevssynk"):

- unsubscribed → `withdraw(esp_unsubscribe)`: the consent ends, an `unsubscribed`
  suppression is added (also for an address the CRM does not know: hash only);
- hard_bounce → `withdraw(esp_bounce)`: suppression `hard_bounce`;
- spam → `withdraw(esp_complaint)`: suppression `complaint`, and an in-app notice to the
  contact's owner (admins when there is none). "Kontakta inte" is not set: the owner
  decides;
- list_addition → `confirm_double_opt_in` for the address's pending double opt-in, only
  when the ESP, read again, has the contact on the audience list and not blocklisted: a
  webhook is a hint, and a confirmation is the one event that lets mail go out;
- soft bounces and anything else are stored as `ignored` without a job.

An event older than the address's latest change in the other direction is `ignored`
(out of order): a late confirmation never re-activates a withdrawn consent, and a late
unsubscribe never ends a consent confirmed after it. An opt-out already in effect is a
`duplicate`. After processing a row holds no address and no payload.

`reconcile_org` is the safety net: it pulls the ESP's unsubscribed and blocklisted
contacts since the last run (minus a day) and suppresses any address that is not yet,
with the event key `reconcile:<hash>:<date>`.
"""

import hashlib
import json
import logging
import secrets
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Final
from uuid import UUID

from crm.audit.service import log_audit_as
from crm.core import clock
from crm.core.config import Settings
from crm.core.db import Database
from crm.core.text import is_email_address, normalize_email
from crm.esp.base import EspClient, EspError, EspEvent
from crm.gdpr.email_hash import email_hash
from crm.newsletter import consent
from crm.newsletter.eligibility import open_suppression
from crm.newsletter.esp_connection import decrypt_key, get_connection, is_connected, request_sync
from crm.newsletter.esp_sync import EspFactory, failure_code
from crm.notifications.service import NewNotification, notify
from crm.security.keyring import Keyring, KeyringError, register_encrypted_column
from crm.tenant.tx import Connection, system_tx

logger = logging.getLogger("crm.newsletter.esp_events")

SOURCE: Final = "newsletter_sync"
# The event's address until it is processed (job arguments are ids only).
EMAIL = register_encrypted_column("esp_webhook_events", "id", "email_enc")
# An event still unprocessed after this (its job was lost) is applied by the nightly run.
STUCK_AFTER: Final = timedelta(minutes=10)
JOB: Final = "esp_webhook_process"
# What the CRM asks the ESP to post.
WEBHOOK_EVENTS: Final[tuple[EspEvent, ...]] = (
    "unsubscribed",
    "hard_bounce",
    "spam",
    "list_addition",
)
# Events with an effect: the rest are stored as `ignored` and never reach a job.
ACTIONABLE: Final = frozenset({"unsubscribed", "hard_bounce", "spam", "list_addition"})
WITHDRAWAL_SOURCE: Final[Mapping[str, str]] = {
    "unsubscribed": "esp_unsubscribe",
    "hard_bounce": "esp_bounce",
    "spam": "esp_complaint",
}
MAX_EVENTS_PER_REQUEST: Final = 100
RETENTION: Final = timedelta(days=180)
RECONCILE_OVERLAP: Final = timedelta(days=1)
# ESP timestamps have whole seconds: a change within the event's second is not newer.
CLOCK_SLACK: Final = timedelta(seconds=1)

# Brevo's event names, and their spellings across its docs, to ours.
_EVENT_NAMES: Final[Mapping[str, str]] = {
    "unsubscribed": "unsubscribed",
    "unsubscribe": "unsubscribed",
    "hardbounce": "hard_bounce",
    "softbounce": "soft_bounce",
    "spam": "spam",
    "complaint": "spam",
    "listaddition": "list_addition",
}


# -- the token -------------------------------------------------------------------------------


def new_token() -> str:
    """A webhook token: 32 random bytes. Only its hash is stored."""
    return secrets.token_urlsafe(32)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def token_matches(authorization: str | None, stored_hash: str | None) -> bool:
    """`Authorization: Bearer <token>` against the stored hash, in constant time."""
    if not authorization or not stored_hash:
        return False
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        return False
    return secrets.compare_digest(token_hash(token.strip()), stored_hash)


def webhook_url(settings: Settings, connection_id: UUID) -> str:
    return f"{settings.app_base_url.rstrip('/')}/api/webhooks/esp/{connection_id}"


# -- parsing ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class ParsedEvent:
    key: str
    event_type: str
    email: str | None
    occurred_at: datetime | None


class InvalidPayload(ValueError):
    pass


def _event_type(value: Any) -> str:
    if not isinstance(value, str):
        return "other"
    return _EVENT_NAMES.get(value.lower().replace("_", "").replace("-", ""), "other")


def _occurred_at(item: Mapping[str, Any]) -> datetime | None:
    for name in ("ts_event", "ts_epoch", "ts"):
        value = item.get(name)
        if isinstance(value, int | float) and not isinstance(value, bool) and value > 0:
            # Brevo's `ts_epoch` is in milliseconds, `ts` and `ts_event` in seconds.
            seconds = value / 1000 if value > 10**11 else value
            try:
                return datetime.fromtimestamp(seconds, UTC)
            except (OverflowError, OSError, ValueError):
                return None
    return None


def _email(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    address = normalize_email(value)
    return address if is_email_address(address) else None


def parse_events(raw: Any) -> list[ParsedEvent]:
    """One event object, or a list of them (a batched webhook). The key is the SHA-256 of
    the event's canonical JSON: Brevo's marketing events carry no event id of their own."""
    items = raw if isinstance(raw, list) else [raw]
    if not items or len(items) > MAX_EVENTS_PER_REQUEST:
        raise InvalidPayload("events")
    events = []
    for item in items:
        if not isinstance(item, dict):
            raise InvalidPayload("event")
        canonical = json.dumps(item, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        events.append(
            ParsedEvent(
                key=hashlib.sha256(canonical.encode()).hexdigest(),
                event_type=_event_type(item.get("event")),
                email=_email(item.get("email")),
                occurred_at=_occurred_at(item),
            )
        )
    return events


# -- receiving -------------------------------------------------------------------------------


async def receive(
    conn: Connection,
    settings: Settings,
    keyring: Keyring,
    org_id: UUID,
    connection_id: UUID,
    event: ParsedEvent,
) -> UUID | None:
    """Store the event once. Returns its id when a job should apply it; None for a
    duplicate and for an event without effect (stored as processed, `ignored`). An
    actionable event keeps its address encrypted until it is processed."""
    actionable = event.event_type in ACTIONABLE and event.email is not None
    hash_value = email_hash(settings, org_id, event.email) if event.email else None
    event_id = uuid.uuid4()
    email_enc = (
        keyring.encrypt(event.email, EMAIL.bind(event_id)) if actionable and event.email else None
    )
    cur = await conn.execute(
        "insert into esp_webhook_events (id, organization_id, connection_id, event_key,"
        " event_type, email_hash, email_enc, occurred_at, processed_at, result)"
        " values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"
        " on conflict (connection_id, event_key) do nothing returning id",
        (
            event_id,
            org_id,
            connection_id,
            event.key,
            event.event_type,
            hash_value,
            email_enc,
            event.occurred_at,
            None if actionable else clock.now(),
            None if actionable else "ignored",
        ),
    )
    row = await cur.fetchone()
    await conn.execute(
        "update esp_connections set last_webhook_at = now() where organization_id = %s and id = %s",
        (org_id, connection_id),
    )
    if row is None or not actionable:
        return None
    return event_id


# -- applying --------------------------------------------------------------------------------


@dataclass(frozen=True)
class Outcome:
    result: str  # applied, duplicate, ignored, error
    code: str | None = None


async def _event(conn: Connection, org_id: UUID, event_id: UUID) -> dict[str, Any] | None:
    cur = await conn.execute(
        "select * from esp_webhook_events where organization_id = %s and id = %s for update",
        (org_id, event_id),
    )
    row = await cur.fetchone()
    return dict(row) if row else None


async def _finish(conn: Connection, org_id: UUID, event_id: UUID, outcome: Outcome) -> None:
    await conn.execute(
        "update esp_webhook_events set processed_at = now(), result = %s, error = %s,"
        " email_enc = null where organization_id = %s and id = %s",
        (outcome.result, outcome.code, org_id, event_id),
    )


async def _latest_confirmation(conn: Connection, org_id: UUID, hash_value: str) -> Any:
    cur = await conn.execute(
        "select max(confirmed_at) as at from marketing_consents"
        " where organization_id = %s and email_hash = %s and status = 'confirmed'",
        (org_id, hash_value),
    )
    row = await cur.fetchone()
    return row["at"] if row else None


async def _latest_opt_out(conn: Connection, org_id: UUID, hash_value: str) -> Any:
    cur = await conn.execute(
        "select greatest("
        " (select max(withdrawn_at) from marketing_consents"
        "   where organization_id = %(org)s and email_hash = %(hash)s),"
        " (select max(created_at) from marketing_suppressions"
        "   where organization_id = %(org)s and email_hash = %(hash)s)) as at",
        {"org": org_id, "hash": hash_value},
    )
    row = await cur.fetchone()
    return row["at"] if row else None


async def _people(conn: Connection, org_id: UUID, email: str) -> list[dict[str, Any]]:
    cur = await conn.execute(
        "select distinct p.id, p.owner_user_id from people p"
        " join person_emails e on e.organization_id = p.organization_id and e.person_id = p.id"
        " where p.organization_id = %s and lower(e.email) = %s"
        " and p.deleted_at is null and e.deleted_at is null",
        (org_id, email),
    )
    return [dict(row) for row in await cur.fetchall()]


async def _notify_complaint(conn: Connection, org_id: UUID, event_id: UUID, email: str) -> None:
    """ "{namn} markerade nyhetsbrevet som skräppost och har spärrats för utskick" to each
    contact's owner, or to the admins when it has none."""
    for person in await _people(conn, org_id, email):
        recipients = [person["owner_user_id"]] if person["owner_user_id"] else []
        if not recipients:
            cur = await conn.execute(
                "select user_id from memberships where organization_id = %s"
                " and status = 'active' and role in ('owner', 'admin')",
                (org_id,),
            )
            recipients = [row["user_id"] for row in await cur.fetchall()]
        for user_id in recipients:
            await notify(
                conn,
                org_id,
                NewNotification(
                    recipient_user_id=user_id,
                    type="newsletter_complaint",
                    link_path=f"/people/{person['id']}",
                    entity=("person", person["id"]),
                    dedupe_key=f"newsletter_complaint:{event_id}:{person['id']}",
                ),
            )


async def _opt_out(conn: Connection, org_id: UUID, event: dict[str, Any], email: str) -> Outcome:
    hash_value = event["email_hash"]
    occurred = event["occurred_at"] or event["received_at"]
    confirmed = await _latest_confirmation(conn, org_id, hash_value)
    if confirmed is not None and confirmed > occurred + CLOCK_SLACK:
        # Subscribed again after this event: an old unsubscribe must not end that.
        return Outcome("ignored", "out_of_order")
    active = await conn.execute(
        "select 1 from marketing_consents where organization_id = %s and email_hash = %s"
        " and status in ('pending', 'confirmed') limit 1",
        (org_id, hash_value),
    )
    if await active.fetchone() is None and await open_suppression(conn, org_id, [hash_value]):
        return Outcome("duplicate")
    await consent.withdraw(
        conn,
        org_id,
        hash_value,
        source=WITHDRAWAL_SOURCE[event["event_type"]],
        actor_user_id=None,
    )
    if event["event_type"] == "spam":
        await _notify_complaint(conn, org_id, event["id"], email)
    return Outcome("applied")


async def _confirm(
    conn: Connection,
    org_id: UUID,
    event: dict[str, Any],
    in_esp: bool,
) -> Outcome:
    hash_value = event["email_hash"]
    cur = await conn.execute(
        "select id from marketing_consents where organization_id = %s and email_hash = %s"
        " and basis = 'double_opt_in' and status = 'pending'"
        " order by created_at desc limit 1",
        (org_id, hash_value),
    )
    pending = await cur.fetchone()
    if pending is None:
        return Outcome("ignored", "no_pending_consent")
    occurred = event["occurred_at"] or event["received_at"]
    opted_out = await _latest_opt_out(conn, org_id, hash_value)
    if opted_out is not None and opted_out > occurred + CLOCK_SLACK:
        return Outcome("ignored", "out_of_order")
    if not in_esp:
        return Outcome("ignored", "not_on_list_in_esp")
    await consent.confirm_double_opt_in(conn, org_id, pending["id"], occurred, actor_user_id=None)
    await request_sync(conn, org_id)
    return Outcome("applied")


async def _confirmed_in_esp(
    db: Database,
    keyring: Keyring,
    factory: EspFactory,
    org_id: UUID,
    email: str,
) -> bool | str:
    """True when the ESP has the contact on the audience list and not blocklisted; an
    error code when the ESP could not be read."""
    async with system_tx(db, org_id, SOURCE) as conn:
        connection = await get_connection(conn, org_id)
    if not is_connected(connection):
        return "not_connected"
    assert connection is not None  # noqa: S101 - is_connected
    client: EspClient = factory(connection["provider"], decrypt_key(keyring, connection))
    try:
        state = await client.get_contact(email)
    except EspError as error:
        return failure_code(error)
    finally:
        close = getattr(client, "aclose", None)
        if close is not None:
            await close()
    return (
        state is not None
        and not state.blocklisted
        and connection["audience_list_id"] in state.list_ids
    )


async def process_event(
    db: Database,
    settings: Settings,
    keyring: Keyring,
    factory: EspFactory,
    org_id: UUID,
    event_id: UUID,
) -> Outcome | None:
    """Apply one stored event; None when it was processed already (a repeated job)."""
    async with system_tx(db, org_id, SOURCE) as conn:
        event = await _event(conn, org_id, event_id)
    if event is None or event["processed_at"] is not None:
        return None
    try:
        address = _email(keyring.decrypt(event["email_enc"], EMAIL.bind(event_id)))
    except (KeyringError, TypeError):
        address = None
    if address is None or email_hash(settings, org_id, address) != event["email_hash"]:
        async with system_tx(db, org_id, SOURCE) as conn:
            await _finish(conn, org_id, event_id, Outcome("error", "address_unreadable"))
        return Outcome("error", "address_unreadable")

    in_esp: bool | str = False
    if event["event_type"] == "list_addition":
        in_esp = await _confirmed_in_esp(db, keyring, factory, org_id, address)

    async with system_tx(db, org_id, SOURCE) as conn:
        event = await _event(conn, org_id, event_id)
        if event is None or event["processed_at"] is not None:
            return None
        if isinstance(in_esp, str):
            outcome = Outcome("error", in_esp)
        elif event["event_type"] == "list_addition":
            outcome = await _confirm(conn, org_id, event, in_esp)
        else:
            outcome = await _opt_out(conn, org_id, event, address)
        await _finish(conn, org_id, event_id, outcome)
        if outcome.result == "applied":
            await log_audit_as(
                conn,
                organization_id=org_id,
                actor_user_id=None,
                actor_type="system",
                request_id=None,
                action="esp.event_applied",
                target=("esp_connection", event["connection_id"]),
                metadata={"event_type": event["event_type"]},
            )
    if outcome.result == "error":
        logger.warning(
            "esp webhook event failed",
            extra={"org_id": str(org_id), "event_type": event["event_type"], "code": outcome.code},
        )
    return outcome


# -- the nightly reconciliation -------------------------------------------------------------


async def reconcile_org(
    db: Database,
    settings: Settings,
    keyring: Keyring,
    factory: EspFactory,
    org_id: UUID,
) -> dict[str, Any]:
    """Suppress every address the ESP reports as unsubscribed or blocklisted since the
    last run (minus a day) that the CRM has not suppressed yet; then purge processed
    webhook events older than 180 days. Idempotent: a second run the same day applies
    nothing."""
    started = clock.now()
    result: dict[str, Any] = {}
    retried = await _process_stuck(db, settings, keyring, factory, org_id, started)
    if retried:
        result["retried"] = retried
    async with system_tx(db, org_id, SOURCE) as conn:
        connection = await get_connection(conn, org_id)
    if is_connected(connection):
        assert connection is not None  # noqa: S101 - is_connected
        result |= await _reconcile(db, settings, keyring, factory, org_id, connection, started)
    async with system_tx(db, org_id, SOURCE) as conn:
        cur = await conn.execute(
            "delete from esp_webhook_events where organization_id = %s"
            " and coalesce(processed_at, received_at) < %s",
            (org_id, started - RETENTION),
        )
        if cur.rowcount:
            result["purged"] = cur.rowcount
            await log_audit_as(
                conn,
                organization_id=org_id,
                actor_user_id=None,
                actor_type="system",
                request_id=None,
                action="esp.webhook_events_purged",
                metadata={"count": cur.rowcount},
            )
    return result


async def _process_stuck(
    db: Database,
    settings: Settings,
    keyring: Keyring,
    factory: EspFactory,
    org_id: UUID,
    now: datetime,
) -> int:
    """Apply the events whose job never ran (the queue was down at the time)."""
    async with system_tx(db, org_id, SOURCE) as conn:
        cur = await conn.execute(
            "select id from esp_webhook_events where organization_id = %s"
            " and processed_at is null and received_at < %s order by received_at",
            (org_id, now - STUCK_AFTER),
        )
        stuck = [row["id"] for row in await cur.fetchall()]
    done = 0
    for event_id in stuck:
        if await process_event(db, settings, keyring, factory, org_id, event_id) is not None:
            done += 1
    return done


async def _reconcile(
    db: Database,
    settings: Settings,
    keyring: Keyring,
    factory: EspFactory,
    org_id: UUID,
    connection: dict[str, Any],
    started: datetime,
) -> dict[str, Any]:
    since = (connection["last_reconciled_at"] or connection["connected_at"] or started) - (
        RECONCILE_OVERLAP
    )
    client: EspClient = factory(connection["provider"], decrypt_key(keyring, connection))
    try:
        emails = await client.list_unsubscribed_since(since)
    except EspError as error:
        code = failure_code(error)
        async with system_tx(db, org_id, SOURCE) as conn:
            await conn.execute(
                "update esp_connections set last_reconcile_result = %s"
                " where organization_id = %s and id = %s",
                (json.dumps({"error": code}), org_id, connection["id"]),
            )
            await log_audit_as(
                conn,
                organization_id=org_id,
                actor_user_id=None,
                actor_type="system",
                request_id=None,
                action="esp.reconcile_failed",
                target=("esp_connection", connection["id"]),
                metadata={"code": code},
            )
        logger.warning("esp reconcile failed", extra={"org_id": str(org_id), "esp_code": code})
        return {"error": code}
    finally:
        close = getattr(client, "aclose", None)
        if close is not None:
            await close()

    day = started.date().isoformat()
    counts = {"checked": 0, "applied": 0, "already": 0}
    async with system_tx(db, org_id, SOURCE) as conn:
        for raw in emails:
            address = _email(raw)
            if address is None:
                continue
            counts["checked"] += 1
            hash_value = email_hash(settings, org_id, address)
            if await open_suppression(conn, org_id, [hash_value]):
                counts["already"] += 1
                continue
            cur = await conn.execute(
                "insert into esp_webhook_events (organization_id, connection_id, event_key,"
                " event_type, email_hash, occurred_at, processed_at, result)"
                " values (%s, %s, %s, 'unsubscribed', %s, %s, now(), 'applied')"
                " on conflict (connection_id, event_key) do nothing returning id",
                (org_id, connection["id"], f"reconcile:{hash_value}:{day}", hash_value, started),
            )
            if await cur.fetchone() is None:
                counts["already"] += 1
                continue
            await consent.withdraw(
                conn, org_id, hash_value, source="esp_unsubscribe", actor_user_id=None
            )
            counts["applied"] += 1
        await conn.execute(
            "update esp_connections set last_reconciled_at = %s, last_reconcile_result = %s,"
            " reconcile_missed_at = case when %s > 0 then %s else reconcile_missed_at end"
            " where organization_id = %s and id = %s",
            (
                started,
                json.dumps(counts),
                counts["applied"],
                started,
                org_id,
                connection["id"],
            ),
        )
        await log_audit_as(
            conn,
            organization_id=org_id,
            actor_user_id=None,
            actor_type="system",
            request_id=None,
            action="esp.reconcile_completed",
            target=("esp_connection", connection["id"]),
            metadata=counts,
        )
    return counts


async def nightly_orgs(db: Database) -> list[UUID]:
    async with db.transaction() as conn:
        cur = await conn.execute("select crm_esp_nightly_orgs() as id")
        return [row["id"] for row in await cur.fetchall()]


async def webhook_connection(db: Database, connection_id: UUID) -> tuple[UUID, str] | None:
    """The public endpoint's lookup: (organization, token hash) of a connected connection
    with a webhook, else None."""
    async with db.transaction() as conn:
        cur = await conn.execute(
            "select organization_id, webhook_token_hash from crm_esp_webhook_connection(%s)",
            (connection_id,),
        )
        row = await cur.fetchone()
    if row is None:
        return None
    return row["organization_id"], row["webhook_token_hash"]
