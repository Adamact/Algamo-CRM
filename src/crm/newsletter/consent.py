"""Newsletter consent records and the marketing suppression list (#138).

Every consent is a row of `marketing_consents` with its proof (the wording agreed to,
its version, the source, the times and, if the organization stores them, IP address and
user agent). Every "no" is a row of `marketing_suppressions`: a keyed hash of the address
(crm.gdpr.email_hash, the same as the GDPR suppression list), never the address, and
never deleted. Each organization is its own controller: hashes are per organization.

    await record_signup(conn, settings, org_id, email=..., person_id=..., ...)  # pending
    await confirm_double_opt_in(conn, org_id, consent_id)   # confirmed; lifts suppressions
    await set_existing_customer(conn, settings, org_id, person_id, ...)  # 19 § andra st.
    await end_existing_customer(conn, org_id, person_id, actor_user_id=...)  # no suppression
    await withdraw(conn, org_id, email_hash, source=..., actor_user_id=...)  # + suppression
    await suppress(conn, settings, org_id, email, reason=..., source=..., ...)

All of it runs in the caller's transaction, with the organization set (org_tx or
system_tx), so the history trigger records the actor of every change. Errors are
ApiError codes (R5). Nothing is ever sent (R1).
"""

from datetime import date, datetime
from typing import Any
from uuid import UUID

from crm.core import clock
from crm.core.config import Settings
from crm.core.errors import ApiError
from crm.core.text import is_email_address, normalize_email
from crm.gdpr.email_hash import email_hash
from crm.newsletter.eligibility import is_customer, open_suppression
from crm.newsletter.esp_connection import request_sync
from crm.newsletter.settings import org_newsletter_settings
from crm.newsletter.terms import (
    ACTIVE,
    CHANNEL,
    REASON_FOR_WITHDRAWAL,
    REASONS,
    SOURCES,
    WITHDRAWAL_FOR_REASON,
    WITHDRAWAL_SOURCES,
)
from crm.tenant.tx import Connection

# The source of a suppression written by the erasure cascade.
ERASURE_SOURCE = "gdpr_erasure"


def clean_address(value: Any) -> str:
    """The address as person_emails stores it, or 422 `invalid_field` `email`."""
    if not isinstance(value, str):
        raise ApiError(422, "invalid_field", details={"field": "email"})
    address = normalize_email(value)
    if len(address) > 320 or not is_email_address(address):
        raise ApiError(422, "invalid_field", details={"field": "email"})
    return address


async def _person(conn: Connection, org_id: UUID, person_id: UUID) -> dict[str, Any]:
    """A live contact of this organization (404 otherwise), locked for the transaction."""
    cur = await conn.execute(
        "select id, company_id from people where organization_id = %s and id = %s"
        " and deleted_at is null and merged_into_id is null for update",
        (org_id, person_id),
    )
    row = await cur.fetchone()
    if row is None:
        raise ApiError(404, "not_found")
    return dict(row)


async def primary_email(conn: Connection, org_id: UUID, person_id: UUID) -> str | None:
    cur = await conn.execute(
        "select email from person_emails where organization_id = %s and person_id = %s"
        " and is_primary and deleted_at is null",
        (org_id, person_id),
    )
    row = await cur.fetchone()
    return row["email"] if row else None


async def _active(conn: Connection, org_id: UUID, hash_value: str) -> dict[str, Any] | None:
    cur = await conn.execute(
        "select * from marketing_consents where organization_id = %s and email_hash = %s"
        " and channel = %s and status = any(%s) for update",
        (org_id, hash_value, CHANNEL, list(ACTIVE)),
    )
    row = await cur.fetchone()
    return dict(row) if row else None


async def record_signup(
    conn: Connection,
    settings: Settings,
    org_id: UUID,
    *,
    email: str,
    person_id: UUID | None,
    consent_text: str | None,
    consent_text_version: str | None,
    source: str,
    source_detail: str | None = None,
    ip_address: str | None = None,
    user_agent: str | None = None,
    actor_user_id: UUID | None = None,
) -> dict[str, Any]:
    """A double opt-in signup: a `pending` consent until the person confirms. A signup for
    an address that is already confirmed changes nothing and returns that consent; one
    that is still pending replaces it (the old one expires). An open suppression stays
    until the confirmation lifts it. IP address and user agent are kept only when the
    organization's `store_consent_ip` is on."""
    if source not in SOURCES:
        raise ApiError(422, "invalid_field", details={"field": "source"})
    address = clean_address(email)
    hash_value = email_hash(settings, org_id, address)
    if person_id is not None:
        await _person(conn, org_id, person_id)
    existing = await _active(conn, org_id, hash_value)
    if existing is not None and existing["status"] == "confirmed":
        return existing
    now = clock.now()
    if existing is not None:
        await conn.execute(
            "update marketing_consents set status = 'expired', expired_at = %s,"
            " updated_by_user_id = %s where organization_id = %s and id = %s",
            (now, actor_user_id, org_id, existing["id"]),
        )
    store_ip = (await org_newsletter_settings(conn, org_id)).store_consent_ip
    cur = await conn.execute(
        "insert into marketing_consents (organization_id, person_id, email_hash, email,"
        " channel, basis, status, source, source_detail, consent_text, consent_text_version,"
        " ip_address, user_agent, requested_at, created_by_user_id, updated_by_user_id)"
        " values (%s, %s, %s, %s, %s, 'double_opt_in', 'pending', %s, %s, %s, %s, %s, %s,"
        " %s, %s, %s) returning *",
        (
            org_id,
            person_id,
            hash_value,
            address,
            CHANNEL,
            source,
            source_detail,
            consent_text,
            consent_text_version,
            ip_address if store_ip else None,
            user_agent if store_ip else None,
            now,
            actor_user_id,
            actor_user_id,
        ),
    )
    row = await cur.fetchone()
    assert row is not None  # noqa: S101 - insert ... returning
    return dict(row)


async def confirm_double_opt_in(
    conn: Connection,
    org_id: UUID,
    consent_id: UUID,
    confirmed_at: datetime | None = None,
    *,
    actor_user_id: UUID | None = None,
) -> dict[str, Any]:
    """Confirm a pending double opt-in and lift every open suppression of its address:
    the rows stay, with `lifted_at` and `lifted_by_consent_id`. Confirming twice changes
    nothing. 404 for an unknown consent, 409 `newsletter_consent_not_pending` for one that
    was withdrawn or expired. The signup that asked for it (#143) says `confirmed`."""
    cur = await conn.execute(
        "select * from marketing_consents where organization_id = %s and id = %s for update",
        (org_id, consent_id),
    )
    consent = await cur.fetchone()
    if consent is None:
        raise ApiError(404, "not_found")
    if consent["status"] == "confirmed":
        return dict(consent)
    if consent["status"] != "pending" or consent["basis"] != "double_opt_in":
        raise ApiError(409, "newsletter_consent_not_pending")
    when = confirmed_at or clock.now()
    cur = await conn.execute(
        "update marketing_consents set status = 'confirmed', confirmed_at = %s,"
        " updated_by_user_id = %s where organization_id = %s and id = %s returning *",
        (when, actor_user_id, org_id, consent_id),
    )
    row = await cur.fetchone()
    assert row is not None  # noqa: S101 - the row is locked above
    await conn.execute(
        "update marketing_suppressions set lifted_at = %s, lifted_by_consent_id = %s"
        " where organization_id = %s and email_hash = %s and lifted_at is null",
        (when, consent_id, org_id, consent["email_hash"]),
    )
    # The website signup that asked for it (#143) is confirmed too.
    await conn.execute(
        "update newsletter_signups set status = 'confirmed' where organization_id = %s"
        " and consent_id = %s and status in ('doi_started', 'failed')",
        (org_id, consent_id),
    )
    return dict(row)


async def set_existing_customer(
    conn: Connection,
    settings: Settings,
    org_id: UUID,
    person_id: UUID,
    *,
    customer_since: date,
    opt_out_offered: bool,
    actor_user_id: UUID,
) -> dict[str, Any]:
    """Record that the contact may get the newsletter as an existing customer
    (marknadsföringslagen 19 § andra stycket), attested by `actor_user_id`. Only when a
    free opt-out was offered when the address was collected (422 `opt_out_not_offered`)
    and the contact's company is a customer (422 `company_not_customer`: "Företaget är
    inte markerat som kund."). Never for an address that opted out (409
    `newsletter_suppressed`: only a new double opt-in lifts that) or that already has a
    live consent (409 `newsletter_consent_active`)."""
    if opt_out_offered is not True:
        raise ApiError(422, "opt_out_not_offered")
    if customer_since > clock.today():
        raise ApiError(422, "invalid_field", details={"field": "customer_since"})
    person = await _person(conn, org_id, person_id)
    if not await is_customer(conn, org_id, person["company_id"]):
        raise ApiError(422, "company_not_customer")
    address = await primary_email(conn, org_id, person_id)
    if address is None:
        raise ApiError(422, "no_email")
    hash_value = email_hash(settings, org_id, address)
    if await open_suppression(conn, org_id, [hash_value]) is not None:
        raise ApiError(409, "newsletter_suppressed")
    if await _active(conn, org_id, hash_value) is not None:
        raise ApiError(409, "newsletter_consent_active")
    now = clock.now()
    cur = await conn.execute(
        "insert into marketing_consents (organization_id, person_id, email_hash, email,"
        " channel, basis, status, source, source_detail, requested_at, confirmed_at,"
        " customer_since, opt_out_offered_at_collection, attested_by_user_id,"
        " created_by_user_id, updated_by_user_id)"
        " values (%s, %s, %s, %s, %s, 'existing_customer', 'confirmed', 'crm_manual',"
        " 'existing_customer_attestation', %s, %s, %s, true, %s, %s, %s) returning *",
        (
            org_id,
            person_id,
            hash_value,
            address,
            CHANNEL,
            now,
            now,
            customer_since,
            actor_user_id,
            actor_user_id,
            actor_user_id,
        ),
    )
    row = await cur.fetchone()
    assert row is not None  # noqa: S101 - insert ... returning
    return dict(row)


async def end_existing_customer(
    conn: Connection, org_id: UUID, person_id: UUID, *, actor_user_id: UUID | None
) -> list[dict[str, Any]]:
    """Withdraw the contact's existing-customer basis (`withdrawal_source` `crm_manual`).
    No suppression: the person did not opt out. 404 when there is none."""
    await _person(conn, org_id, person_id)
    cur = await conn.execute(
        "update marketing_consents set status = 'withdrawn', withdrawn_at = %s,"
        " withdrawal_source = 'crm_manual', updated_by_user_id = %s"
        " where organization_id = %s and person_id = %s and channel = %s"
        " and basis = 'existing_customer' and status = any(%s) returning *",
        (clock.now(), actor_user_id, org_id, person_id, CHANNEL, list(ACTIVE)),
    )
    rows = [dict(row) for row in await cur.fetchall()]
    if not rows:
        raise ApiError(404, "not_found")
    return rows


async def _withdraw_and_suppress(
    conn: Connection,
    org_id: UUID,
    hash_value: str,
    *,
    withdrawal_source: str,
    reason: str,
    source: str,
    actor_user_id: UUID | None,
    note: str | None,
) -> dict[str, Any]:
    now = clock.now()
    cur = await conn.execute(
        "update marketing_consents set status = 'withdrawn', withdrawn_at = %s,"
        " withdrawal_source = %s, updated_by_user_id = %s"
        " where organization_id = %s and email_hash = %s and channel = %s"
        " and status = any(%s) returning *",
        (now, withdrawal_source, actor_user_id, org_id, hash_value, CHANNEL, list(ACTIVE)),
    )
    consents = [dict(row) for row in await cur.fetchall()]
    cur = await conn.execute(
        "insert into marketing_suppressions (organization_id, email_hash, reason, source,"
        " note, created_at, created_by_user_id) values (%s, %s, %s, %s, %s, %s, %s)"
        " returning *",
        (org_id, hash_value, reason, source, note or None, now, actor_user_id),
    )
    suppression = await cur.fetchone()
    assert suppression is not None  # noqa: S101 - insert ... returning
    # The ESP list loses the address within about a minute, not at the next 15-minute
    # sync (#141).
    await request_sync(conn, org_id)
    return {"consents": consents, "suppression": dict(suppression)}


async def withdraw(
    conn: Connection,
    org_id: UUID,
    email_hash: str,
    *,
    source: str,
    actor_user_id: UUID | None,
    note: str | None = None,
) -> dict[str, Any]:
    """Withdraw the address's live consent (if any) and add exactly one suppression with
    the matching reason, in the caller's transaction. `source` is a withdrawal source
    (`esp_unsubscribe`, `esp_bounce`, `esp_complaint`, `crm_manual`, `erasure`); a null
    actor is the system (Nyhetsbrevssynk). Returns `{"consents": [...], "suppression"}`."""
    if source not in WITHDRAWAL_SOURCES:
        raise ApiError(422, "invalid_field", details={"field": "source"})
    return await _withdraw_and_suppress(
        conn,
        org_id,
        email_hash,
        withdrawal_source=source,
        reason=REASON_FOR_WITHDRAWAL[source],
        source=source,
        actor_user_id=actor_user_id,
        note=note,
    )


async def suppress(
    conn: Connection,
    settings: Settings,
    org_id: UUID,
    email: str,
    *,
    reason: str,
    source: str,
    actor_user_id: UUID | None,
    note: str | None = None,
) -> dict[str, Any]:
    """Suppress an address, in the CRM or not (an unsubscribe for an unknown address, a
    phone request, an admin block). A live consent of the address ends with it."""
    if reason not in REASONS:
        raise ApiError(422, "invalid_field", details={"field": "reason"})
    address = clean_address(email)
    return await _withdraw_and_suppress(
        conn,
        org_id,
        email_hash(settings, org_id, address),
        withdrawal_source=WITHDRAWAL_FOR_REASON[reason],
        reason=reason,
        source=source,
        actor_user_id=actor_user_id,
        note=note,
    )


async def opt_out_person(
    conn: Connection,
    settings: Settings,
    org_id: UUID,
    person_id: UUID,
    *,
    actor_user_id: UUID | None,
    note: str | None,
) -> list[dict[str, Any]]:
    """ "Avregistrera" on a contact: every address of the contact, and every address a
    live consent of theirs was given for, is withdrawn and suppressed (`crm_manual`,
    reason `manual_opt_out`). 422 `no_email` when there is no address at all."""
    await _person(conn, org_id, person_id)
    cur = await conn.execute(
        "select email from person_emails where organization_id = %s and person_id = %s"
        " and deleted_at is null order by is_primary desc, created_at, id",
        (org_id, person_id),
    )
    hashes: dict[str, None] = {}
    for row in await cur.fetchall():
        try:
            hashes[email_hash(settings, org_id, row["email"])] = None
        except ValueError:
            continue
    cur = await conn.execute(
        "select email_hash from marketing_consents where organization_id = %s"
        " and person_id = %s and channel = %s and status = any(%s)",
        (org_id, person_id, CHANNEL, list(ACTIVE)),
    )
    for row in await cur.fetchall():
        hashes[row["email_hash"]] = None
    if not hashes:
        raise ApiError(422, "no_email")
    results = []
    for value in hashes:
        results.append(
            await withdraw(
                conn, org_id, value, source="crm_manual", actor_user_id=actor_user_id, note=note
            )
        )
    return results


# --- the GDPR erasure (#116) --------------------------------------------------------------


async def consent_ids_for_subject(
    conn: Connection, org_id: UUID, person_ids: list[UUID], hashes: list[str]
) -> list[UUID]:
    """The consent rows an erasure of these contacts deletes: linked to them, or given for
    one of their addresses (a signup that was never linked to the contact)."""
    cur = await conn.execute(
        "select id from marketing_consents where organization_id = %s"
        " and (person_id = any(%s) or email_hash = any(%s))",
        (org_id, person_ids, hashes),
    )
    return [row["id"] for row in await cur.fetchall()]


async def add_erased_suppressions(
    conn: Connection, org_id: UUID, hashes: list[str], *, actor_user_id: UUID | None
) -> int:
    """An `erased` suppression for each hash that has no open one yet. Existing rows are
    never touched. Returns how many were added."""
    added = 0
    for value in dict.fromkeys(hashes):
        cur = await conn.execute(
            "insert into marketing_suppressions (organization_id, email_hash, reason, source,"
            " created_by_user_id)"
            " select %s, %s, 'erased', %s, %s where not exists ("
            " select 1 from marketing_suppressions where organization_id = %s"
            " and email_hash = %s and lifted_at is null)",
            (org_id, value, ERASURE_SOURCE, actor_user_id, org_id, value),
        )
        added += cur.rowcount
    return added
