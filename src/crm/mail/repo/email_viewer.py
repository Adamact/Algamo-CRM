"""The viewer-scoped read layer for synced email (#80): the only code that returns stored
email to a user. System jobs (send and reply detection, rematching, erasure) use
crm.mail.repo.messages_internal; the table-access guard
(tests/unit/test_email_tables_access.py) keeps it that way.

- `list_for_viewer(...)`: a record's emails (messages and prepared drafts), newest first,
  keyset-paginated on `(at, id)`.
- `get_for_viewer(...)`: one message with its body, for **Visa hela meddelandet**.

What a viewer sees of a message is decided at read time (crm.mail.redaction), so a change
of a member's share level applies to already synced mail at once, without copies:

- the viewer owns a source of the message (it was found in their mailbox): everything;
- otherwise the most permissive `share_level` among the message's live sources in this
  organization. A link that was removed keeps its last level.

Prepared drafts (`email_drafts`, #74) are CRM records that a member wrote in the CRM: they
are not redacted. Everything runs in the caller's org transaction and names
`organization_id` in every statement.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from psycopg import sql

from crm.mail.redaction import effective_access, redact
from crm.tenant.tx import Connection

RecordType = Literal["person", "company", "deal"]
Filter = Literal["all", "sent", "received", "drafts"]
RECORD_TYPES: tuple[RecordType, ...] = ("person", "company", "deal")
FILTERS: tuple[Filter, ...] = ("all", "sent", "received", "drafts")

# Draft status -> the chip on the timeline: "Ej skickat ännu", "Skickat", "Ej skickat",
# "Utkastet raderades".
DRAFT_CHIPS = {
    "pending": "not_sent_yet",
    "created": "not_sent_yet",
    "unknown": "not_sent_yet",
    "sent": "sent",
    "failed": "not_sent",
    "abandoned": "not_sent",
    "deleted": "deleted",
}


@dataclass(frozen=True)
class Scope:
    """Which emails a record shows: those with a participant who is one of `contacts` or
    is linked to `company`, plus the drafts `draft_column` names."""

    contacts: list[UUID]
    company: UUID | None
    draft_column: str
    draft_ids: list[UUID]


async def record_scope(
    conn: Connection, org_id: UUID, entity_type: RecordType, entity_id: UUID
) -> Scope:
    """- Kontaktperson: the contact's emails and the drafts to them.
    - Företag: emails of the company and of its contacts, drafts to its contacts.
    - Affär: emails of the deal's company and contact person, drafts linked to the deal.
    """
    if entity_type == "person":
        return Scope([entity_id], None, "contact_id", [entity_id])
    if entity_type == "company":
        people = await _company_people(conn, org_id, entity_id)
        return Scope(people, entity_id, "contact_or_company", people)
    cur = await conn.execute(
        "select company_id, primary_contact_id from deals where organization_id = %s and id = %s",
        (org_id, entity_id),
    )
    deal = await cur.fetchone()
    if deal is None:
        return Scope([], None, "deal_id", [entity_id])
    contacts = [deal["primary_contact_id"]] if deal["primary_contact_id"] else []
    if deal["company_id"] is not None:
        contacts += await _company_people(conn, org_id, deal["company_id"])
    return Scope(contacts, deal["company_id"], "deal_id", [entity_id])


async def _company_people(conn: Connection, org_id: UUID, company_id: UUID) -> list[UUID]:
    # Soft-deleted contacts too: restoring one brings its emails back unchanged.
    cur = await conn.execute(
        "select id from people where organization_id = %s and company_id = %s",
        (org_id, company_id),
    )
    return [row["id"] for row in await cur.fetchall()]


# The message's sources with each one's share level (the link's latest row: a removed link
# keeps its last level), aggregated for one viewer.
_SOURCES = """
cross join lateral (
    select bool_or(s.user_id = %(viewer)s) as owned,
           array_agg(l.share_level) as levels,
           (array_agg(s.web_link order by s.created_at)
               filter (where s.user_id = %(viewer)s))[1] as own_web_link,
           (array_agg(s.user_id order by case l.share_level when 'full' then 3
               when 'subject' then 2 else 1 end desc, s.created_at))[1] as shared_by
      from email_message_sources s
      left join lateral (
          select k.share_level from mail_account_org_links k
           where k.organization_id = s.organization_id and k.mail_account_id = s.mail_account_id
           order by k.deleted_at desc nulls first, k.created_at desc
           limit 1
      ) l on true
     where s.organization_id = m.organization_id and s.email_message_id = m.id
       and s.deleted_at is null
) src
"""

_MESSAGE_COLUMNS = """
m.id, m.direction, m.subject, m.body_preview, m.conversation_id, m.from_address,
m.from_name, m.sent_at, m.received_at, m.has_attachments, m.is_auto_reply, m.is_bounce,
coalesce(case when m.direction = 'outbound' then m.sent_at else m.received_at end,
         m.received_at, m.sent_at, m.created_at) as at,
exists (select 1 from outreach_events e where e.organization_id = m.organization_id
        and e.email_message_id = m.id and e.type = 'reply' and e.voided_at is null)
    as is_reply,
src.owned, src.levels, src.own_web_link, src.shared_by,
(select u.display_name from users u where u.id = src.shared_by) as shared_by_name
"""

_MESSAGES = sql.SQL("""
select * from (select {columns} from email_messages m {sources}
 where m.organization_id = %(org)s and m.deleted_at is null and src.owned is not null
   and (%(direction)s::text is null or m.direction = %(direction)s)
   and exists (select 1 from email_participants p
                where p.organization_id = m.organization_id and p.email_message_id = m.id
                  and p.deleted_at is null
                  and (p.contact_id = any(%(contacts)s)
                       or (%(company)s::uuid is not null and p.company_id = %(company)s)))
) x
where (%(before_at)s::timestamptz is null or (x.at, x.id) < (%(before_at)s, %(before_id)s))
order by x.at desc, x.id desc
limit %(limit)s
""").format(columns=sql.SQL(_MESSAGE_COLUMNS), sources=sql.SQL(_SOURCES))

_ONE_MESSAGE = sql.SQL("""
select {columns}, m.body_text from email_messages m {sources}
 where m.organization_id = %(org)s and m.id = %(id)s and m.deleted_at is null
""").format(columns=sql.SQL(_MESSAGE_COLUMNS), sources=sql.SQL(_SOURCES))

_DRAFT_TARGET = {
    "contact_id": sql.SQL("d.contact_id = any(%(drafts)s)"),
    "contact_or_company": sql.SQL("(d.contact_id = any(%(drafts)s) or d.company_id = %(company)s)"),
    "deal_id": sql.SQL("d.deal_id = any(%(drafts)s)"),
}

_DRAFTS = sql.SQL("""
select d.id, d.status, d.subject, d.to_addresses, d.cc_addresses, d.user_id, d.contact_id,
       d.deal_id, d.sent_at, d.dnc_override_reason, d.open_method, d.created_at as at,
       d.batch_id, b.name as batch_name
  from email_drafts d
  left join outreach_batches b on b.organization_id = d.organization_id and b.id = d.batch_id
 where d.organization_id = %(org)s and d.deleted_at is null and {target}
   and (%(before_at)s::timestamptz is null or (d.created_at, d.id) < (%(before_at)s, %(before_id)s))
 order by d.created_at desc, d.id desc
 limit %(limit)s
""")


def _kind(row: dict[str, Any]) -> str:
    if row["direction"] == "outbound":
        return "sent"
    if row["is_bounce"]:
        return "bounce"
    if row["is_auto_reply"]:
        return "auto_reply"
    return "reply" if row["is_reply"] else "received"


async def _participants(
    conn: Connection, org_id: UUID, message_ids: list[UUID]
) -> dict[UUID, list[dict[str, Any]]]:
    if not message_ids:
        return {}
    cur = await conn.execute(
        "select p.email_message_id, p.role, p.address, p.display_name, p.contact_id,"
        " p.member_user_id, nullif(btrim(concat_ws(' ', c.first_name, c.last_name)), '')"
        " as contact_name"
        " from email_participants p"
        " left join people c on c.organization_id = p.organization_id and c.id = p.contact_id"
        " where p.organization_id = %s and p.email_message_id = any(%s) and p.deleted_at is null"
        " order by p.email_message_id, case p.role when 'from' then 0 when 'to' then 1"
        " when 'cc' then 2 else 3 end, p.address",
        (org_id, message_ids),
    )
    found: dict[UUID, list[dict[str, Any]]] = {}
    for row in await cur.fetchall():
        found.setdefault(row["email_message_id"], []).append(
            {
                "role": row["role"],
                "address": row["address"],
                "name": row["display_name"],
                "contact_id": str(row["contact_id"]) if row["contact_id"] else None,
                "contact_name": row["contact_name"],
                "member_user_id": str(row["member_user_id"]) if row["member_user_id"] else None,
            }
        )
    return found


def _message(row: dict[str, Any], people: list[dict[str, Any]]) -> dict[str, Any]:
    # Participants by their header; only from, to and cc are listed, never bcc.
    by_header: dict[str, list[dict[str, Any]]] = {}
    for person in people:
        by_header.setdefault(person["role"], []).append(person)
    visible = {
        "type": "message",
        "id": str(row["id"]),
        "at": row["at"],
        "event": _kind(row),
        "direction": row["direction"],
        "subject": row["subject"],
        "body_preview": row["body_preview"],
        "conversation_id": row["conversation_id"],
        "sent_at": row["sent_at"].isoformat() if row["sent_at"] else None,
        "received_at": row["received_at"].isoformat() if row["received_at"] else None,
        "has_attachments": row["has_attachments"],
        "from": (by_header.get("from") or [None])[0]
        or {"role": "from", "address": row["from_address"], "name": row["from_name"]},
        "to": by_header.get("to", []),
        "cc": by_header.get("cc", []),
        "web_link": row["own_web_link"],
        "shared_by_user_id": str(row["shared_by"]) if row["shared_by"] else None,
        # "Innehållet delas inte av {namn}".
        "shared_by_name": row["shared_by_name"],
    }
    if "body_text" in row:
        visible["body_text"] = row["body_text"]
    return redact(visible, effective_access(bool(row["owned"]), row["levels"] or []))


def _draft(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "draft",
        "id": str(row["id"]),
        "at": row["at"],
        "event": "draft",
        "status": DRAFT_CHIPS.get(row["status"], "not_sent_yet"),
        "subject": row["subject"],
        "to": list(row["to_addresses"] or []),
        "cc": list(row["cc_addresses"] or []),
        "user_id": str(row["user_id"]),
        "contact_id": str(row["contact_id"]),
        "deal_id": str(row["deal_id"]) if row["deal_id"] else None,
        "sent_at": row["sent_at"].isoformat() if row["sent_at"] else None,
        # Prepared despite "Kontakta inte", and why (#112).
        "dnc_override_reason": row["dnc_override_reason"],
        # How it was opened: `gmail` reads "Utkast öppnat i Gmail" (#124), never "skickat".
        "open_method": row["open_method"],
        # Prepared in an outreach batch ("Utkast skapat i Outlook (utskick: {namn})", #144).
        "batch": (
            {"id": str(row["batch_id"]), "name": row["batch_name"]} if row["batch_id"] else None
        ),
    }


async def list_for_viewer(
    conn: Connection,
    org_id: UUID,
    viewer_user_id: UUID | None,
    *,
    entity_type: RecordType,
    entity_id: UUID,
    email_filter: Filter = "all",
    before: tuple[datetime, UUID] | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    """A record's messages and drafts as this viewer may see them, newest first, at most
    `limit`, older than `before` (the previous page's last `(at, id)`). Each item has
    `type` ("message" or "draft") and `at` (a datetime: the real sent or received time, or
    when the draft was prepared)."""
    if entity_type not in RECORD_TYPES:
        raise ValueError(f"no emails for {entity_type!r}")
    scope = await record_scope(conn, org_id, entity_type, entity_id)
    params: dict[str, Any] = {
        "org": org_id,
        "viewer": viewer_user_id,
        "contacts": scope.contacts,
        "company": scope.company,
        "drafts": scope.draft_ids,
        "before_at": before[0] if before else None,
        "before_id": before[1] if before else None,
        "limit": limit,
    }
    items: list[dict[str, Any]] = []
    if email_filter != "drafts":
        direction = {"sent": "outbound", "received": "inbound"}.get(email_filter)
        cur = await conn.execute(_MESSAGES, {**params, "direction": direction})
        rows = await cur.fetchall()
        people = await _participants(conn, org_id, [r["id"] for r in rows])
        items += [_message(row, people.get(row["id"], [])) for row in rows]
    if email_filter in ("all", "drafts"):
        query = _DRAFTS.format(target=_DRAFT_TARGET[scope.draft_column])
        cur = await conn.execute(query, params)
        items += [_draft(row) for row in await cur.fetchall()]
    items.sort(key=lambda item: (item["at"], item["id"]), reverse=True)
    return items[:limit]


async def get_for_viewer(
    conn: Connection, org_id: UUID, viewer_user_id: UUID | None, message_id: UUID
) -> dict[str, Any] | None:
    """One message with `body_text` (plain text), redacted for this viewer; None when it
    is not a live message of this organization."""
    cur = await conn.execute(
        _ONE_MESSAGE, {"org": org_id, "viewer": viewer_user_id, "id": message_id}
    )
    row = await cur.fetchone()
    if row is None or row["owned"] is None:
        return None
    people = await _participants(conn, org_id, [row["id"]])
    return _message(row, people.get(row["id"], []))


_SUBJECTS = sql.SQL("""
select m.id, m.subject, src.owned, src.levels from email_messages m {sources}
 where m.organization_id = %(org)s and m.id = any(%(ids)s) and m.deleted_at is null
""").format(sources=sql.SQL(_SOURCES))


async def subjects_for_viewer(
    conn: Connection, org_id: UUID, viewer_user_id: UUID | None, message_ids: Iterable[UUID]
) -> dict[UUID, str | None]:
    """Each message's subject line as this viewer may see it, for one-line summaries such
    as "Senast kontaktad" on Följ upp idag (#384): the same rule as the timeline, None
    where the share level hides it (`metadata`). A message that is not a live message of
    this organization, or has no live source, is left out."""
    ids = list(dict.fromkeys(message_ids))
    if not ids:
        return {}
    cur = await conn.execute(_SUBJECTS, {"org": org_id, "viewer": viewer_user_id, "ids": ids})
    subjects: dict[UUID, str | None] = {}
    for row in await cur.fetchall():
        if row["owned"] is None:
            continue
        access = effective_access(bool(row["owned"]), row["levels"] or [])
        subjects[row["id"]] = redact({"subject": row["subject"]}, access)["subject"]
    return subjects
