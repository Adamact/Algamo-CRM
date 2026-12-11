"""Likely duplicate pairs in one organization (#63).

    page = await duplicate_pairs(conn, ctx, "company", offset=0, limit=50)

Companies
- same organisationsnummer: cannot happen between live companies (a partial unique index
  forbids it since #42), so it is no reason here; differing ones veto the domain reason
- same domain, never a free-mail domain and not when both have different org.nr: strong
- same LinkedIn URL: strong
- alike name (`f_normalize_company_name`, trigram similarity >= 0.55): weak, with a score

Contacts
- an equal e-mail address: cannot happen (unique per organization since #53), so no reason
- the same phone number, mobile or landline in either field: strong
- same LinkedIn URL: strong
- alike name (`f_normalize_person_name`, trigram similarity >= 0.55): weak, with a score

Only live records (not deleted, not merged), never a dismissed pair, always this
organization (RLS plus an explicit filter; the name search reads the organization from
the transaction, never a parameter). Strong pairs first, then by name similarity. Pairs
are computed per request, capped at `MAX_PAIRS`; no background job at this scale.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Literal
from uuid import UUID

from crm.domain.company_name import NAME_SIMILARITY
from crm.domain.free_mail_domains import is_free_mail_domain
from crm.domain.org_number import format_org_number
from crm.tenant.context import OrgContext
from crm.tenant.tx import Connection

EntityType = Literal["company", "person"]
ENTITY_TYPES: tuple[EntityType, ...] = ("company", "person")
MAX_PAIRS = 2000
STRONG = ("domain", "phone", "linkedin_url")

_COMPANY_EQUAL = {
    "domain": (
        "select a.id as a, b.id as b, lower(a.domain) as value from companies a"
        " join companies b on b.organization_id = a.organization_id"
        " and lower(b.domain) = lower(a.domain) and b.id > a.id"
        " and b.deleted_at is null and b.merged_into_id is null"
        " and not (a.org_number is not null and b.org_number is not null"
        " and a.org_number <> b.org_number)"
        " where a.organization_id = %(org)s and a.domain is not null and a.domain <> ''"
        " and a.deleted_at is null and a.merged_into_id is null"
    ),
    "linkedin_url": (
        "select a.id as a, b.id as b, null::text as value from companies a"
        " join companies b on b.organization_id = a.organization_id"
        " and lower(b.linkedin_url) = lower(a.linkedin_url) and b.id > a.id"
        " and b.deleted_at is null and b.merged_into_id is null"
        " where a.organization_id = %(org)s and a.linkedin_url is not null"
        " and a.linkedin_url <> '' and a.deleted_at is null and a.merged_into_id is null"
    ),
}

_PERSON_EQUAL = {
    "phone": (
        "select a.id as a, b.id as b, null::text as value from people a"
        " join people b on b.organization_id = a.organization_id"
        " and b.id > a.id and b.deleted_at is null and b.merged_into_id is null"
        " and (b.mobile_phone in (a.mobile_phone, a.phone)"
        " or b.phone in (a.mobile_phone, a.phone))"
        " where a.organization_id = %(org)s"
        " and (a.mobile_phone is not null or a.phone is not null)"
        " and a.deleted_at is null and a.merged_into_id is null"
    ),
    "linkedin_url": (
        "select a.id as a, b.id as b, null::text as value from people a"
        " join people b on b.organization_id = a.organization_id"
        " and lower(b.linkedin_url) = lower(a.linkedin_url) and b.id > a.id"
        " and b.deleted_at is null and b.merged_into_id is null"
        " where a.organization_id = %(org)s and a.linkedin_url is not null"
        " and a.linkedin_url <> '' and a.deleted_at is null and a.merged_into_id is null"
    ),
}


@dataclass
class Pair:
    a: UUID
    b: UUID
    reasons: list[str] = field(default_factory=list)
    score: float | None = None

    @property
    def strong(self) -> bool:
        return any(r in STRONG for r in self.reasons)

    def sort_key(self) -> tuple[int, float, str, str]:
        strong = sum(1 for r in self.reasons if r in STRONG)
        return (-strong, -(self.score or 0.0), str(self.a), str(self.b))


def ordered(x: UUID, y: UUID) -> tuple[UUID, UUID]:
    """A pair is stored and compared with the smaller id first."""
    return (x, y) if str(x) < str(y) else (y, x)


async def dismissed(conn: Connection, ctx: OrgContext, entity_type: str) -> set[tuple[UUID, UUID]]:
    cur = await conn.execute(
        "select record_a_id, record_b_id from duplicate_dismissals"
        " where organization_id = %s and entity_type = %s and revoked_at is null",
        (ctx.org.id, entity_type),
    )
    return {(row["record_a_id"], row["record_b_id"]) for row in await cur.fetchall()}


async def find_pairs(conn: Connection, ctx: OrgContext, entity_type: EntityType) -> list[Pair]:
    """Every likely pair of live records, dismissed ones left out, strongest first."""
    pairs: dict[tuple[UUID, UUID], Pair] = {}
    queries = _COMPANY_EQUAL if entity_type == "company" else _PERSON_EQUAL
    for reason, query in queries.items():
        cur = await conn.execute(query + " limit %(cap)s", {"org": ctx.org.id, "cap": MAX_PAIRS})
        for row in await cur.fetchall():
            if reason == "domain" and is_free_mail_domain(row["value"]):
                continue
            key = ordered(row["a"], row["b"])
            pair = pairs.setdefault(key, Pair(*key))
            if reason not in pair.reasons:
                pair.reasons.append(reason)
    cur = await conn.execute(
        "select a, b, score from crm_duplicate_name_pairs(%s::text, %s::real, %s::int)",
        (entity_type, NAME_SIMILARITY, MAX_PAIRS),
    )
    for row in await cur.fetchall():
        key = ordered(row["a"], row["b"])
        pair = pairs.setdefault(key, Pair(*key))
        pair.reasons.append("name")
        pair.score = round(float(row["score"]), 2)
    hidden = await dismissed(conn, ctx, entity_type)
    found = [p for key, p in pairs.items() if key not in hidden]
    found.sort(key=Pair.sort_key)
    return found[:MAX_PAIRS]


async def summaries(
    conn: Connection, ctx: OrgContext, entity_type: str, ids: Sequence[UUID]
) -> dict[UUID, dict[str, Any]]:
    """What a pair card shows of each record: name, a few identifying fields, when."""
    if not ids:
        return {}
    if entity_type == "company":
        cur = await conn.execute(
            "select c.id, c.name, c.org_number, c.domain, c.city, c.created_at,"
            " c.deleted_at, u.display_name as owner_name"
            " from companies c left join users u on u.id = c.owner_user_id"
            " where c.organization_id = %s and c.id = any(%s)",
            (ctx.org.id, list(ids)),
        )
        return {
            row["id"]: {
                "id": str(row["id"]),
                "name": row["name"],
                "org_number": format_org_number(row["org_number"]) if row["org_number"] else None,
                "domain": row["domain"],
                "city": row["city"],
                "owner_name": row["owner_name"],
                "created_at": row["created_at"].isoformat(),
                "deleted": row["deleted_at"] is not None,
            }
            for row in await cur.fetchall()
        }
    cur = await conn.execute(
        "select p.id, p.first_name, p.last_name, p.job_title, p.created_at, p.deleted_at,"
        " c.name as company_name, u.display_name as owner_name,"
        " (select e.email from person_emails e where e.person_id = p.id"
        "  and e.deleted_at is null order by e.is_primary desc, e.created_at limit 1) as email"
        " from people p left join companies c on c.id = p.company_id"
        " left join users u on u.id = p.owner_user_id"
        " where p.organization_id = %s and p.id = any(%s)",
        (ctx.org.id, list(ids)),
    )
    return {
        row["id"]: {
            "id": str(row["id"]),
            "name": " ".join(x for x in (row["first_name"], row["last_name"]) if x) or row["email"],
            "email": row["email"],
            "company_name": row["company_name"],
            "job_title": row["job_title"],
            "owner_name": row["owner_name"],
            "created_at": row["created_at"].isoformat(),
            "deleted": row["deleted_at"] is not None,
        }
        for row in await cur.fetchall()
    }


def pair_out(pair: Pair, records: dict[UUID, dict[str, Any]]) -> dict[str, Any] | None:
    a, b = records.get(pair.a), records.get(pair.b)
    if a is None or b is None:
        return None
    return {
        "a": a,
        "b": b,
        "reasons": [
            {"kind": r, **({"score": pair.score} if r == "name" else {})} for r in pair.reasons
        ],
        "strength": "strong" if pair.strong else "weak",
    }


async def duplicate_pairs(
    conn: Connection, ctx: OrgContext, entity_type: EntityType, *, offset: int, limit: int
) -> dict[str, Any]:
    """One page of pairs, and how many there are (the tab's badge)."""
    pairs = await find_pairs(conn, ctx, entity_type)
    page = pairs[offset : offset + limit]
    records = await summaries(conn, ctx, entity_type, [i for p in page for i in (p.a, p.b)])
    end = offset + len(page)
    return {
        "pairs": [out for p in page if (out := pair_out(p, records)) is not None],
        "total": len(pairs),
        "next_cursor": str(end) if end < len(pairs) else None,
    }


async def counts(conn: Connection, ctx: OrgContext) -> dict[str, int]:
    return {t: len(await find_pairs(conn, ctx, t)) for t in ENTITY_TYPES}
