"""Re-matching stored email when contacts or companies change (#79).

Runs in the worker (`mail_rematch_contact`, `mail_rematch_company`) in a transaction with
the organization in context and the system actor ("E-postsynk"), so every link change is
in the history as the mail sync. Only that organization's participants are touched.

- A contact's addresses link the participants with those addresses; an address that was
  removed from the contact unlinks its participants (they may then match a company by
  domain). A soft-deleted contact keeps its links, so a restore brings the timeline back.
- A company's domain links unmatched participants at that domain (and its subdomains);
  participants it matched by a domain the company no longer has are unlinked. Free-mail
  domains and the organization's "match on company domain" setting are respected.
"""

from uuid import UUID

from crm.mail.exclusions import matches as address_matches
from crm.mail.free_email_domains import is_free_email_domain
from crm.mail.ingest.matcher import company_for_domain
from crm.mail.ingest.normalize import domain_of, normalize_address
from crm.mail.repo.messages_internal import load_directory
from crm.tenant.tx import Connection


def _ascii_domain(domain: str | None) -> str | None:
    if not domain:
        return None
    address = normalize_address(f"x@{domain.strip().lstrip('@')}")
    return domain_of(address) if address else None


async def _match_domains(conn: Connection, organization_id: UUID, rows: list[dict]) -> int:
    """Give unlinked participants a company by domain where one matches."""
    if not rows:
        return 0
    directory = await load_directory(conn, organization_id, {r["address"] for r in rows})
    linked = 0
    for row in rows:
        company = company_for_domain(domain_of(row["address"]), directory)
        if company is None:
            continue
        await conn.execute(
            "update email_participants set company_id = %s, matched_by = 'company_domain'"
            " where organization_id = %s and id = %s",
            (company, organization_id, row["id"]),
        )
        linked += 1
    return linked


async def rematch_contact(
    conn: Connection, organization_id: UUID, person_id: UUID
) -> dict[str, int]:
    cur = await conn.execute(
        "select company_id, deleted_at from people where organization_id = %s and id = %s",
        (organization_id, person_id),
    )
    person = await cur.fetchone()
    if person is None or person["deleted_at"] is not None:
        return {"linked": 0, "unlinked": 0}
    cur = await conn.execute(
        "select email from person_emails where organization_id = %s and person_id = %s"
        " and deleted_at is null",
        (organization_id, person_id),
    )
    addresses = sorted(
        {a for row in await cur.fetchall() if (a := normalize_address(row["email"]))}
    )
    cur = await conn.execute(
        "update email_participants set contact_id = null, company_id = null, matched_by = null"
        " where organization_id = %s and contact_id = %s and not (address = any(%s))"
        " returning id, address",
        (organization_id, person_id, addresses),
    )
    unlinked = [dict(r) for r in await cur.fetchall()]
    await _match_domains(conn, organization_id, unlinked)
    cur = await conn.execute(
        "update email_participants set contact_id = %s, company_id = %s, matched_by = 'contact'"
        " where organization_id = %s and address = any(%s) and member_user_id is null"
        " and (contact_id is distinct from %s or company_id is distinct from %s)"
        " returning id",
        (
            person_id,
            person["company_id"],
            organization_id,
            addresses,
            person_id,
            person["company_id"],
        ),
    )
    linked = len(await cur.fetchall())
    await rematch_meetings(conn, organization_id, person_id, addresses)
    return {"linked": linked, "unlinked": len(unlinked)}


async def rematch_meetings(
    conn: Connection, organization_id: UUID, person_id: UUID, addresses: list[str]
) -> None:
    """Synced meetings (#127) follow the contact's addresses too: participants at a removed
    address let go of the contact, participants at its addresses (not members) take it.
    A meeting the contact now takes part in counts as booked with it (#128)."""
    # Imported here: the deal and follow-up services import the mail package.
    from crm.meetings.meeting_booked import StoredMeeting, on_meetings_stored

    await conn.execute(
        "update calendar_event_participants set person_id = null"
        " where organization_id = %s and person_id = %s and not (email = any(%s))",
        (organization_id, person_id, addresses),
    )
    cur = await conn.execute(
        "update calendar_event_participants set person_id = %s"
        " where organization_id = %s and email = any(%s) and user_id is null"
        " and deleted_at is null and person_id is distinct from %s returning event_id",
        (person_id, organization_id, addresses, person_id),
    )
    events = sorted({row["event_id"] for row in await cur.fetchall()})
    await on_meetings_stored(
        conn, organization_id, [StoredMeeting(event_id, {person_id}) for event_id in events]
    )


async def rematch_company(
    conn: Connection, organization_id: UUID, company_id: UUID
) -> dict[str, int]:
    cur = await conn.execute(
        "select c.domain, c.deleted_at,"
        " coalesce((o.settings -> 'mail' ->> 'match_company_domain')::boolean, true) as enabled"
        " from companies c join organizations o on o.id = c.organization_id"
        " where c.organization_id = %s and c.id = %s",
        (organization_id, company_id),
    )
    company = await cur.fetchone()
    if company is None or company["deleted_at"] is not None:
        return {"linked": 0, "unlinked": 0}
    domain = _ascii_domain(company["domain"])
    usable = bool(domain and company["enabled"] and not is_free_email_domain(domain))
    pattern = f"@{domain}" if usable else None

    cur = await conn.execute(
        "select id, address from email_participants where organization_id = %s"
        " and company_id = %s and matched_by = 'company_domain'",
        (organization_id, company_id),
    )
    stale = [
        dict(r)
        for r in await cur.fetchall()
        if pattern is None or not address_matches(r["address"], pattern)
    ]
    for row in stale:
        await conn.execute(
            "update email_participants set company_id = null, matched_by = null"
            " where organization_id = %s and id = %s",
            (organization_id, row["id"]),
        )
    await _match_domains(conn, organization_id, stale)
    linked = 0
    if pattern is not None:
        cur = await conn.execute(
            "update email_participants set company_id = %s, matched_by = 'company_domain'"
            " where organization_id = %s and contact_id is null and member_user_id is null"
            " and matched_by is null and crm_mail_address_excluded(address, %s)"
            " returning id",
            (company_id, organization_id, pattern),
        )
        linked = len(await cur.fetchall())
    return {"linked": linked, "unlinked": len(stale)}
