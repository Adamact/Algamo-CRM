"""Newsletter signups from the organization's website (#143).

The website's server posts a signed signup (crm.api.public_newsletter_signup). `receive`
stores it once per `(endpoint, submission_id)`, with the validated payload encrypted until
it is processed (job arguments are ids only). `process_signup`, as the system ("Anmälan
till nyhetsbrevet"):

1. finds the contact by any of their addresses, or creates one (`data_source='web_form'`,
   `legal_basis='consent'`, no pipeline, no outreach change);
2. does nothing more for an address already confirmed;
3. records a `pending` consent with the exact checkbox text, its version, the source and,
   when the organization allows it, the IP address and user agent (#138);
4. asks the ESP to send its double-opt-in confirmation (`start_double_opt_in`, #140). The
   ESP sends it; the CRM never does (R1). The ESP's webhook (#142) confirms the consent.

A suppressed address still gets the confirmation email: it is the person's own request.
The suppression is lifted only by the confirmation, never by the signup.

`expire_and_purge` (daily): pending double opt-ins older than 7 days expire, and a contact
the signup created is erased after 30 days if it was never confirmed and has no other data
or activity (GDPR art. 5.1.e), through the erasure cascade (#116) with the reason
`unconfirmed_signup_purge`, which adds no suppression: the person can sign up again.
"""

import json
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Final
from uuid import UUID, uuid4

from psycopg import sql
from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator

from crm.audit.service import log_audit_as
from crm.auth.permissions import PERMISSIONS
from crm.core import clock
from crm.core.config import Settings
from crm.core.db import Database
from crm.core.errors import ApiError
from crm.core.text import is_email_address, normalize_email
from crm.esp.base import EspClient, EspError, EspRateLimited, EspUnavailable
from crm.gdpr import erasure
from crm.gdpr.email_hash import email_hash
from crm.kunder import people
from crm.merge.registry import all_relations
from crm.newsletter import consent
from crm.newsletter.esp_connection import decrypt_key, get_connection, is_connected
from crm.newsletter.esp_sync import EspFactory, failure_code
from crm.newsletter.signup_endpoints import consent_text_for
from crm.privacy.contacts import update_contact_privacy
from crm.security.keyring import Keyring, KeyringError, register_encrypted_column
from crm.tenant.tx import Connection, system_tx

logger = logging.getLogger("crm.newsletter.signup")

SOURCE: Final = "newsletter_signup"
JOB: Final = "newsletter_signup_process"
PAYLOAD = register_encrypted_column("newsletter_signups", "id", "payload_enc")
PENDING_DAYS: Final = 7
PURGE_AFTER: Final = timedelta(days=30)
STUCK_AFTER: Final = timedelta(hours=1)
# What a signup itself leaves on a contact: never "other data" for the purge.
_OWN_TABLES: Final = frozenset({"person_emails", "marketing_consents"})


class SignupPayload(BaseModel):
    """What the website's server posts. Unknown fields are ignored."""

    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    submission_id: str = Field(min_length=1, max_length=200)
    email: str = Field(max_length=320)
    first_name: str | None = Field(default=None, max_length=100)
    last_name: str | None = Field(default=None, max_length=100)
    company: str | None = Field(default=None, max_length=200)
    consent_given: StrictBool
    consent_text_version: int = Field(ge=1)
    form_url: str | None = Field(default=None, max_length=500)
    submitted_at: str | None = Field(default=None, max_length=40)
    client_ip: str | None = Field(default=None, max_length=64)
    user_agent: str | None = Field(default=None, max_length=500)
    honeypot: str | None = Field(default=None, max_length=500)

    @field_validator("consent_given")
    @classmethod
    def _given(cls, value: bool) -> bool:
        if value is not True:
            raise ValueError("consent must be given")
        return value


@dataclass(frozen=True)
class _Org:
    id: UUID


@dataclass(frozen=True)
class _NoUser:
    id: None = None


@dataclass(frozen=True)
class SignupContext:
    """What the KUN services need from an OrgContext, for the job: the organization, no
    user, the record permissions, and the system as the actor."""

    org: _Org
    user: _NoUser = field(default_factory=_NoUser)
    permissions: frozenset[str] = frozenset(PERMISSIONS)
    request_id: str | None = None
    actor_type: str = "system"


# -- receiving -------------------------------------------------------------------------------


def address_of(payload: SignupPayload) -> str | None:
    address = normalize_email(payload.email)
    return address if is_email_address(address) else None


async def receive(
    conn: Connection,
    settings: Settings,
    keyring: Keyring,
    org_id: UUID,
    endpoint_id: UUID,
    payload: SignupPayload,
    *,
    rejected: str | None = None,
) -> UUID | None:
    """Store the signup once. Returns its id when a job should process it; None for a
    repeated `submission_id` and for one stored as `rejected` (`rejected` is the reason:
    the honeypot, an invalid address, too many signups for the address)."""
    address = address_of(payload)
    if rejected is None and payload.honeypot:
        rejected = "honeypot"
    if rejected is None and address is None:
        rejected = "invalid_email"
    signup_id = uuid4()
    stored = None
    if rejected is None and address is not None:
        stored = keyring.encrypt(
            json.dumps(
                {
                    "email": address,
                    "first_name": payload.first_name or None,
                    "last_name": payload.last_name or None,
                    "company": payload.company or None,
                    "version": payload.consent_text_version,
                    "ip": payload.client_ip or None,
                    "user_agent": payload.user_agent or None,
                }
            ),
            PAYLOAD.bind(signup_id),
        )
    cur = await conn.execute(
        "insert into newsletter_signups (id, organization_id, endpoint_id,"
        " external_submission_id, email_hash, payload_enc, status, error, processed_at)"
        " values (%s, %s, %s, %s, %s, %s, %s, %s, %s)"
        " on conflict (endpoint_id, external_submission_id) do nothing returning id",
        (
            signup_id,
            org_id,
            endpoint_id,
            payload.submission_id,
            email_hash(settings, org_id, address) if address else None,
            stored,
            "rejected" if rejected else "received",
            rejected,
            clock.now() if rejected else None,
        ),
    )
    if await cur.fetchone() is None or rejected:
        return None
    return signup_id


# -- processing ------------------------------------------------------------------------------


async def _signup(conn: Connection, org_id: UUID, signup_id: UUID) -> dict[str, Any] | None:
    cur = await conn.execute(
        "select * from newsletter_signups where organization_id = %s and id = %s for update",
        (org_id, signup_id),
    )
    row = await cur.fetchone()
    return dict(row) if row else None


async def _finish(
    conn: Connection,
    org_id: UUID,
    signup_id: UUID,
    status: str,
    error: str | None = None,
    **links: Any,
) -> None:
    await conn.execute(
        "update newsletter_signups set status = %s, error = %s, processed_at = now(),"
        " payload_enc = null, person_id = coalesce(%s, person_id),"
        " created_person = created_person or %s, consent_id = coalesce(%s, consent_id)"
        " where organization_id = %s and id = %s",
        (
            status,
            error,
            links.get("person_id"),
            bool(links.get("created_person")),
            links.get("consent_id"),
            org_id,
            signup_id,
        ),
    )


async def find_person(conn: Connection, org_id: UUID, address: str) -> UUID | None:
    """The oldest live contact with the address among any of their emails."""
    cur = await conn.execute(
        "select p.id from people p join person_emails e"
        " on e.organization_id = p.organization_id and e.person_id = p.id"
        " where p.organization_id = %s and lower(e.email) = %s and e.deleted_at is null"
        " and p.deleted_at is null and p.merged_into_id is null"
        " order by p.created_at, p.id limit 1",
        (org_id, address),
    )
    row = await cur.fetchone()
    return row["id"] if row else None


async def _create_person(
    conn: Connection, org_id: UUID, data: dict[str, Any], endpoint_name: str
) -> UUID:
    ctx: Any = SignupContext(_Org(org_id))
    values = {"first_name": data.get("first_name"), "last_name": data.get("last_name")}
    emails = [{"email": data["email"], "is_primary": True}]
    try:
        created = await people.create_person(
            conn, ctx, values, emails, provenance=("web_form", endpoint_name)
        )
    except ApiError as error:
        # A likely duplicate (#42) by name: the address is new, so this is a new contact.
        if error.code != "duplicate_candidates":
            raise
        candidates = (error.details or {}).get("candidates") or []
        created = await people.create_person(
            conn,
            ctx,
            values,
            emails,
            provenance=("web_form", endpoint_name),
            acknowledged_duplicate_ids=[c["id"] for c in candidates],
        )
    person_id: UUID = created["id"]
    await update_contact_privacy(conn, ctx, person_id, {"legal_basis": "consent"})
    return person_id


@dataclass(frozen=True)
class _Plan:
    address: str
    attributes: dict[str, str]
    list_id: str
    template_ref: str
    redirect_url: str
    provider: str
    api_key: str


async def process_signup(
    db: Database,
    settings: Settings,
    keyring: Keyring,
    factory: EspFactory,
    org_id: UUID,
    signup_id: UUID,
    *,
    final_attempt: bool = True,
) -> str | None:
    """Process one stored signup; returns its new status, or None when it was processed
    already (a repeated job). An ESP that is down or rate-limited raises, so the job is
    retried, unless this is the `final_attempt`: the signup is then `failed`."""
    async with system_tx(db, org_id, SOURCE) as conn:
        plan = await _prepare(conn, settings, keyring, org_id, signup_id)
    if plan is None or isinstance(plan, str):
        return plan
    client: EspClient = factory(plan.provider, plan.api_key)
    error: str | None = None
    try:
        await client.start_double_opt_in(
            plan.address, plan.attributes, plan.list_id, plan.template_ref, plan.redirect_url
        )
    except (EspUnavailable, EspRateLimited):
        if not final_attempt:
            raise
        error = "esp:unavailable"
    except EspError as failure:
        error = f"esp:{failure_code(failure)}"[:100]
    finally:
        close = getattr(client, "aclose", None)
        if close is not None:
            await close()
    async with system_tx(db, org_id, SOURCE) as conn:
        await _finish(conn, org_id, signup_id, "failed" if error else "doi_started", error)
    if error:
        logger.warning(
            "newsletter signup: the ESP refused the confirmation",
            extra={"org_id": str(org_id), "code": error},
        )
        return "failed"
    return "doi_started"


async def _prepare(
    conn: Connection, settings: Settings, keyring: Keyring, org_id: UUID, signup_id: UUID
) -> _Plan | str | None:
    """Everything before the ESP call, in one transaction: the contact, the pending
    consent and what to ask the ESP. A status string when there is nothing to ask."""
    signup = await _signup(conn, org_id, signup_id)
    if signup is None or signup["status"] != "received":
        return None
    try:
        data = json.loads(keyring.decrypt(signup["payload_enc"], PAYLOAD.bind(signup_id)))
    except (KeyringError, TypeError, ValueError):
        await _finish(conn, org_id, signup_id, "failed", "payload_unreadable")
        return "failed"
    cur = await conn.execute(
        "select * from newsletter_signup_endpoints where organization_id = %s and id = %s",
        (org_id, signup["endpoint_id"]),
    )
    endpoint = dict(await cur.fetchone() or {})
    connection = await get_connection(conn, org_id)
    if not is_connected(connection):
        await _finish(conn, org_id, signup_id, "failed", "esp_not_connected")
        return "failed"
    assert connection is not None  # noqa: S101 - is_connected
    address = data["email"]
    hash_value = email_hash(settings, org_id, address)
    existing = await conn.execute(
        "select id, person_id from marketing_consents where organization_id = %s"
        " and email_hash = %s and status = 'confirmed' limit 1",
        (org_id, hash_value),
    )
    confirmed = await existing.fetchone()
    if confirmed is not None:
        # Already a subscriber: no new confirmation email.
        await _finish(
            conn,
            org_id,
            signup_id,
            "confirmed",
            person_id=confirmed["person_id"],
            consent_id=confirmed["id"],
        )
        return "confirmed"
    if await _pending(conn, org_id, signup["consent_id"]):
        # An earlier attempt recorded the consent; the ESP call failed. Ask again.
        return _plan(data, connection, endpoint, keyring)
    text = consent_text_for(endpoint, int(data["version"]))
    if text is None:
        await _finish(conn, org_id, signup_id, "rejected", "consent_text_version")
        return "rejected"
    person_id = await find_person(conn, org_id, address)
    created = person_id is None
    try:
        if person_id is None:
            person_id = await _create_person(conn, org_id, data, endpoint["name"])
        row = await consent.record_signup(
            conn,
            settings,
            org_id,
            email=address,
            person_id=person_id,
            consent_text=text,
            consent_text_version=str(data["version"]),
            source="website_form",
            source_detail=endpoint["name"],
            ip_address=data.get("ip"),
            user_agent=data.get("user_agent"),
        )
    except ApiError as error:
        reason = (error.details or {}).get("field")
        await _finish(conn, org_id, signup_id, "failed", f"{error.code}:{reason}"[:100])
        return "failed"
    await conn.execute(
        "update newsletter_signups set person_id = %s, created_person = %s, consent_id = %s"
        " where organization_id = %s and id = %s",
        (person_id, created, row["id"], org_id, signup_id),
    )
    return _plan(data, connection, endpoint, keyring)


async def _pending(conn: Connection, org_id: UUID, consent_id: UUID | None) -> bool:
    if consent_id is None:
        return False
    cur = await conn.execute(
        "select 1 from marketing_consents where organization_id = %s and id = %s"
        " and status = 'pending'",
        (org_id, consent_id),
    )
    return await cur.fetchone() is not None


def _plan(
    data: dict[str, Any],
    connection: dict[str, Any],
    endpoint: dict[str, Any],
    keyring: Keyring,
) -> _Plan:
    attributes = {
        name: data[name] for name in ("first_name", "last_name", "company") if data.get(name)
    }
    return _Plan(
        address=data["email"],
        attributes=attributes,
        list_id=connection["audience_list_id"],
        template_ref=endpoint["doi_template_ref"],
        redirect_url=endpoint["redirect_url"],
        provider=connection["provider"],
        api_key=decrypt_key(keyring, connection),
    )


# -- expiry and the purge --------------------------------------------------------------------


async def _untouched(conn: Connection, org_id: UUID, person_id: UUID) -> bool:
    """A live contact nobody worked with: no member ever changed it, and nothing but its
    addresses and the signup's consents points at it (every reference the merge registry
    knows: deals, notes, tasks, mail, follow-ups, tags, favourites ...)."""
    cur = await conn.execute(
        "select 1 from people where organization_id = %s and id = %s"
        " and deleted_at is null and merged_into_id is null and company_id is null",
        (org_id, person_id),
    )
    if await cur.fetchone() is None:
        return False
    cur = await conn.execute(
        "select 1 from record_events where organization_id = %s and entity_type = 'person'"
        " and entity_id = %s and actor_user_id is not null limit 1",
        (org_id, person_id),
    )
    if await cur.fetchone() is not None:
        return False
    for relation in all_relations():
        if relation.target != "person" or relation.table in _OWN_TABLES:
            continue
        query = sql.SQL(
            "select 1 from {table} where organization_id = %s and {column} = %s and ({live})"
        ).format(
            table=sql.Identifier(relation.table),
            column=sql.Identifier(relation.column),
            live=sql.SQL(relation.live_condition),  # type: ignore[arg-type] # trusted registry SQL
        )
        params: list[Any] = [org_id, person_id]
        if relation.type_column:
            query = query + sql.SQL(" and {type} = %s").format(
                type=sql.Identifier(relation.type_column)
            )
            params.append(relation.type_value)
        cur = await conn.execute(query + sql.SQL(" limit 1"), params)
        if await cur.fetchone() is not None:
            return False
    return True


async def expire_and_purge(
    db: Database, settings: Settings, org_id: UUID, now: datetime | None = None
) -> dict[str, int]:
    """Expire pending double opt-ins after 7 days; erase the contacts unconfirmed signups
    created, 30 days on, if nothing else was done with them."""
    moment = now or clock.now()
    async with system_tx(db, org_id, SOURCE) as conn:
        cur = await conn.execute(
            "update marketing_consents set status = 'expired', expired_at = %s"
            " where organization_id = %s and basis = 'double_opt_in' and status = 'pending'"
            " and requested_at < %s returning id",
            (moment, org_id, moment - timedelta(days=PENDING_DAYS)),
        )
        expired = [row["id"] for row in await cur.fetchall()]
        if expired:
            await conn.execute(
                "update newsletter_signups set status = 'expired' where organization_id = %s"
                " and consent_id = any(%s) and status = 'doi_started'",
                (org_id, expired),
            )
        cur = await conn.execute(
            "select distinct s.person_id from newsletter_signups s"
            " where s.organization_id = %s and s.created_person and s.person_id is not null"
            " and s.received_at < %s"
            " and not exists (select 1 from marketing_consents c"
            "   where c.organization_id = s.organization_id and c.person_id = s.person_id"
            "   and c.status in ('pending', 'confirmed'))"
            " and not exists (select 1 from newsletter_signups later"
            "   where later.organization_id = s.organization_id"
            "   and later.person_id = s.person_id and later.received_at >= %s)",
            (org_id, moment - PURGE_AFTER, moment - PURGE_AFTER),
        )
        candidates = [row["person_id"] for row in await cur.fetchall()]
    purged = 0
    for person_id in candidates:
        async with system_tx(db, org_id, SOURCE) as conn:
            if not await _untouched(conn, org_id, person_id):
                continue
            result = await erasure.erase(
                conn,
                settings,
                org_id,
                person_id,
                reason=erasure.UNCONFIRMED_SIGNUP_PURGE,
                note=None,
                actor_user_id=None,
                journal_dir=settings.gdpr_journal_dir,
            )
            await log_audit_as(
                conn,
                organization_id=org_id,
                actor_user_id=None,
                actor_type="system",
                request_id=None,
                action="newsletter.unconfirmed_signup_purged",
                metadata={"erasure_id": str(result.erasure_id)},
            )
            purged += 1
    return {"expired": len(expired), "purged": purged}


async def process_stuck(
    db: Database, settings: Settings, keyring: Keyring, factory: EspFactory, org_id: UUID
) -> int:
    """Signups whose job never ran (the queue was down): processed now. How many."""
    async with system_tx(db, org_id, SOURCE) as conn:
        cur = await conn.execute(
            "select id from newsletter_signups where organization_id = %s"
            " and status = 'received' and received_at < %s order by received_at limit 500",
            (org_id, clock.now() - STUCK_AFTER),
        )
        ids = [row["id"] for row in await cur.fetchall()]
    for signup_id in ids:
        await process_signup(db, settings, keyring, factory, org_id, signup_id)
    return len(ids)


async def expiry_orgs(db: Database) -> list[UUID]:
    async with db.transaction() as conn:
        cur = await conn.execute("select crm_newsletter_signup_expiry_orgs() as id")
        return [row["id"] for row in await cur.fetchall()]
