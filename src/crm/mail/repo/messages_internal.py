"""System-side reads and writes of stored email (#77). Viewer reads are #80.

Every function runs in a transaction whose context is one organization (`app.org_id`)
with the system actor (source "email-sync"), and names `organization_id` explicitly on
every query and insert. Nothing here reads another organization's rows.
"""

from uuid import UUID

import idna

from crm.mail.ingest.matcher import OrgDirectory, Participant
from crm.mail.ingest.normalize import domain_of, normalize_address, parent_domains, spellings
from crm.mail.provider import ProviderMessage
from crm.privacy.activity import touch_contact_activity
from crm.tenant.tx import Connection

MAX_BODY_CHARS = 100_000


def _ascii_domain(domain: str) -> str:
    try:
        return idna.encode(domain, uts46=True).decode("ascii")
    except idna.IDNAError:
        return domain.lower()


async def load_directory(
    conn: Connection, organization_id: UUID, addresses: set[str]
) -> OrgDirectory:
    """The organization's contacts, members and company domains for these addresses."""
    if not addresses:
        return OrgDirectory()
    candidates = sorted({form for address in addresses for form in spellings(address)})
    contacts: dict[str, tuple[UUID, UUID | None]] = {}
    cur = await conn.execute(
        "select pe.email, pe.person_id, p.company_id from person_emails pe"
        " join people p on p.organization_id = pe.organization_id and p.id = pe.person_id"
        " where pe.organization_id = %s and pe.deleted_at is null and p.deleted_at is null"
        " and pe.email = any(%s) order by pe.is_primary desc, pe.created_at",
        (organization_id, candidates),
    )
    for row in await cur.fetchall():
        key = normalize_address(row["email"])
        if key is not None and key not in contacts:
            contacts[key] = (row["person_id"], row["company_id"])

    members: dict[str, UUID] = {}
    cur = await conn.execute(
        "select u.id, u.email from memberships m join users u on u.id = m.user_id"
        " where m.organization_id = %s and m.status = 'active' and u.email = any(%s)",
        (organization_id, candidates),
    )
    for row in await cur.fetchall():
        key = normalize_address(row["email"])
        if key is not None:
            members[key] = row["id"]
    cur = await conn.execute(
        "select user_id, email_address from crm_mail_links_in_org() where email_address = any(%s)",
        (candidates,),
    )
    for row in await cur.fetchall():
        key = normalize_address(row["email_address"])
        if key is not None:
            members.setdefault(key, row["user_id"])

    domains = {d for address in addresses for d in parent_domains(domain_of(address))}
    domain_forms = sorted(
        domains | {f.rsplit("@", 1)[1] for d in domains for f in spellings(f"x@{d}")}
    )
    company_domains: dict[str, UUID] = {}
    cur = await conn.execute(
        "select id, lower(domain) as domain from companies where organization_id = %s"
        " and deleted_at is null and domain is not null and lower(domain) = any(%s)"
        " order by created_at",
        (organization_id, domain_forms),
    )
    for row in await cur.fetchall():
        company_domains.setdefault(_ascii_domain(row["domain"]), row["id"])

    cur = await conn.execute(
        "select coalesce((settings -> 'mail' ->> 'match_company_domain')::boolean, true)"
        " as enabled from organizations where id = %s",
        (organization_id,),
    )
    setting = await cur.fetchone()
    return OrgDirectory(
        contacts=contacts,
        members=members,
        company_domains=company_domains,
        match_company_domain=bool(setting["enabled"]) if setting else True,
    )


async def continues_conversation(
    conn: Connection, organization_id: UUID, mail_account_id: UUID, conversation_id: str | None
) -> bool:
    """An outbound message of this conversation, from this mailbox, is already stored."""
    if not conversation_id:
        return False
    cur = await conn.execute(
        "select 1 from email_messages m join email_message_sources s"
        " on s.organization_id = m.organization_id and s.email_message_id = m.id"
        " where m.organization_id = %s and m.conversation_id = %s and m.direction = 'outbound'"
        " and s.mail_account_id = %s and m.deleted_at is null limit 1",
        (organization_id, conversation_id, mail_account_id),
    )
    return await cur.fetchone() is not None


def dedupe_key(message: ProviderMessage) -> str:
    if message.internet_message_id:
        return message.internet_message_id.strip()[:1000]
    return f"provider:{message.provider_message_id}"[:1000]


async def store(
    conn: Connection,
    organization_id: UUID,
    mail_account_id: UUID,
    user_id: UUID,
    message: ProviderMessage,
    direction: str,
    matched: list[Participant],
) -> tuple[UUID, bool]:
    """The organization's message (created once), this mailbox's source and, for a new
    message, its participants. Idempotent. Returns (message id, created)."""
    from_address = normalize_address(message.from_.address) if message.from_ else None
    body = message.body_text[:MAX_BODY_CHARS] if message.body_text is not None else None
    cur = await conn.execute(
        """
        insert into email_messages (organization_id, dedupe_key, internet_message_id,
            conversation_id, direction, subject, body_preview, body_text, from_address,
            from_name, sent_at, received_at, has_attachments)
        values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        on conflict (organization_id, dedupe_key) do nothing
        returning id
        """,
        (
            organization_id,
            dedupe_key(message),
            message.internet_message_id,
            message.conversation_id,
            direction,
            message.subject,
            message.body_preview,
            body,
            from_address,
            message.from_.name if message.from_ else None,
            message.sent_at,
            message.received_at,
            message.has_attachments,
        ),
    )
    row = await cur.fetchone()
    created = row is not None
    if row is None:
        cur = await conn.execute(
            "select id from email_messages where organization_id = %s and dedupe_key = %s",
            (organization_id, dedupe_key(message)),
        )
        row = await cur.fetchone()
        assert row is not None  # noqa: S101 - the conflict says it exists
    message_id: UUID = row["id"]
    await conn.execute(
        """
        insert into email_message_sources (organization_id, email_message_id,
            mail_account_id, user_id, provider_message_id, folder_id, web_link)
        values (%s, %s, %s, %s, %s, %s, %s)
        on conflict (organization_id, mail_account_id, provider_message_id) do nothing
        """,
        (
            organization_id,
            message_id,
            mail_account_id,
            user_id,
            message.provider_message_id,
            message.folder_id,
            message.web_link,
        ),
    )
    if created:
        # Mail to or from a contact is activity on it (Gallring, #117).
        await touch_contact_activity(
            conn, organization_id, [p.contact_id for p in matched if p.contact_id]
        )
        for p in matched:
            await conn.execute(
                """
                insert into email_participants (organization_id, email_message_id, role,
                    address, display_name, contact_id, company_id, member_user_id, matched_by)
                values (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    organization_id,
                    message_id,
                    p.role,
                    p.address,
                    p.display_name,
                    p.contact_id,
                    p.company_id,
                    p.member_user_id,
                    p.matched_by,
                ),
            )
    return message_id, created


async def mark_removed(
    conn: Connection, organization_id: UUID, mail_account_id: UUID, provider_ids: list[str]
) -> int:
    cur = await conn.execute(
        "update email_message_sources set source_removed_at = now()"
        " where organization_id = %s and mail_account_id = %s"
        " and provider_message_id = any(%s) and source_removed_at is null",
        (organization_id, mail_account_id, provider_ids),
    )
    return cur.rowcount
