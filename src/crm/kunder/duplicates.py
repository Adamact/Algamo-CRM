"""Duplicate candidates for companies and contacts (#42).

    candidates = await find_duplicate_candidates(conn, ctx, "company", {"name": ..., ...})

Org-scoped, soft-deleted records included (flagged `deleted`), at most 5 candidates, the
strongest first. Each has `reasons` and a `strength`:

Companies
- same organisationsnummer: `hard`
- same domain (never a free-mail or ISP domain, nor one the organization ignores under
  Inställningar → Dubbletter, #59): `strong`
- alike name (`f_normalize_company_name`, trigram similarity >= 0.55, or equal): `soft`

Contacts
- an equal e-mail address, primary or not: `hard`
- same mobile number (E.164): `strong`
- same phone number: `soft` (colleagues share the switchboard)
- same first and last name at the same company, or anywhere when no company is given:
  `soft`

Creating a record runs the same check (`assert_no_unacknowledged`): `hard` matches are
refused by the existing unique rules, `strong` and `soft` ones need the caller to list
them in `acknowledged_duplicate_ids`. Exported for import row matching (IMP) and
contact suggestions (MAIL).
"""

from collections.abc import Collection, Mapping, Sequence
from typing import Any
from uuid import UUID

from crm.audit.service import log_audit
from crm.core.errors import ApiError
from crm.dedupe.settings import ignored_domains_for, is_ignored_domain
from crm.domain.company_name import NAME_SIMILARITY, normalize_company_name
from crm.domain.contact_fields import FieldInvalid, normalize_domain, normalize_phone
from crm.domain.org_number import normalize_org_number
from crm.normalize.names import split_full_name
from crm.tenant.context import OrgContext
from crm.tenant.tx import Connection

ENTITY_TYPES = ("company", "person")
STRENGTHS = ("hard", "strong", "soft")
LIMIT = 5

REASON_STRENGTH = {
    "org_number": "hard",
    "domain": "strong",
    "name": "soft",
    "email": "hard",
    "mobile_phone": "strong",
    "phone": "soft",
}
_BASE_SCORE = {"hard": 3.0, "strong": 2.0, "soft": 1.0}


def _text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _safe(fn: Any, value: Any) -> str | None:
    try:
        result = fn(value)
    except (FieldInvalid, ValueError):
        return None
    return str(result) if result else None


class _Found:
    def __init__(self) -> None:
        self.rows: dict[UUID, dict[str, Any]] = {}

    def add(self, row: Mapping[str, Any], reason: str, score: float | None = None) -> None:
        strength = REASON_STRENGTH[reason]
        entry = self.rows.setdefault(
            row["id"], {"row": dict(row), "reasons": [], "strength": strength, "score": 0.0}
        )
        if reason not in entry["reasons"]:
            entry["reasons"].append(reason)
        if STRENGTHS.index(strength) < STRENGTHS.index(entry["strength"]):
            entry["strength"] = strength
        entry["score"] = max(entry["score"], _BASE_SCORE[strength] + (score or 0.0))

    def ranked(self) -> list[dict[str, Any]]:
        return sorted(
            self.rows.values(),
            key=lambda e: (STRENGTHS.index(e["strength"]), -e["score"], str(e["row"]["id"])),
        )[:LIMIT]


async def _company_candidates(
    conn: Connection, ctx: OrgContext, data: Mapping[str, Any], exclude: UUID | None
) -> list[dict[str, Any]]:
    found = _Found()
    columns = "c.id, c.name, c.deleted_at"
    org_number = _safe(normalize_org_number, _text(data.get("org_number")) or "")
    if org_number:
        cur = await conn.execute(
            f"select {columns} from companies c where c.organization_id = %s"  # noqa: S608 - fixed columns
            " and c.merged_into_id is null and c.org_number = %s and c.id is distinct from %s",
            (ctx.org.id, org_number, exclude),
        )
        for row in await cur.fetchall():
            found.add(row, "org_number")
    domain = _safe(normalize_domain, _text(data.get("domain")))
    if domain is None and _text(data.get("website_url")):
        domain = _safe(normalize_domain, _text(data.get("website_url")))
    if domain and not is_ignored_domain(domain, await ignored_domains_for(conn, ctx.org.id)):
        cur = await conn.execute(
            f"select {columns} from companies c where c.organization_id = %s"  # noqa: S608 - fixed columns
            " and c.merged_into_id is null and lower(c.domain) = %s and c.id is distinct from %s",
            (ctx.org.id, domain.lower(), exclude),
        )
        for row in await cur.fetchall():
            found.add(row, "domain")
    name = normalize_company_name(_text(data.get("name")))
    if name:
        # The trigram index is only usable outside row-level security: the definer
        # function filters on the caller's own organization (migration 0033).
        cur = await conn.execute(
            f"select {columns}, n.score from crm_company_name_candidates(%s, %s::real, 20) n"  # noqa: S608 - fixed columns
            " join companies c on c.id = n.id where c.organization_id = %s"
            " and c.merged_into_id is null"
            " and c.id is distinct from %s order by n.score desc",
            (name, NAME_SIMILARITY, ctx.org.id, exclude),
        )
        for row in await cur.fetchall():
            found.add(row, "name", float(row["score"]))
    return [
        {
            "id": str(e["row"]["id"]),
            "entity_type": "company",
            "name": e["row"]["name"],
            "company": None,
            "deleted": e["row"]["deleted_at"] is not None,
            "deleted_at": e["row"]["deleted_at"].isoformat() if e["row"]["deleted_at"] else None,
            "reasons": e["reasons"],
            "strength": e["strength"],
            "score": round(e["score"], 3),
        }
        for e in found.ranked()
    ]


_PERSON_COLUMNS = (
    "p.id, p.first_name, p.last_name, p.company_id, p.deleted_at,"
    " (select e.email from person_emails e where e.person_id = p.id and e.is_primary"
    " and e.deleted_at is null limit 1) as primary_email"
)
_NAME_EXPR = "f_unaccent(lower(coalesce(p.first_name, '') || ' ' || coalesce(p.last_name, '')))"


async def _person_candidates(
    conn: Connection, ctx: OrgContext, data: Mapping[str, Any], exclude: UUID | None
) -> list[dict[str, Any]]:
    found = _Found()
    emails = data.get("emails") or ([data["email"]] if data.get("email") else [])
    addresses = sorted({str(e).strip().lower() for e in emails if _text(e)})
    if addresses:
        cur = await conn.execute(
            f"select distinct {_PERSON_COLUMNS} from people p join person_emails e"  # noqa: S608 - fixed columns
            " on e.person_id = p.id and e.organization_id = p.organization_id"
            " where p.organization_id = %s and p.merged_into_id is null"
            " and e.email = any(%s) and e.deleted_at is null"
            " and p.id is distinct from %s",
            (ctx.org.id, addresses, exclude),
        )
        for row in await cur.fetchall():
            found.add(row, "email")
    for field in ("mobile_phone", "phone"):
        number = _safe(normalize_phone, _text(data.get(field)))
        if number:
            cur = await conn.execute(
                f"select {_PERSON_COLUMNS} from people p where p.organization_id = %s"  # noqa: S608 - fixed columns
                f" and p.merged_into_id is null and p.{field} = %s and p.id is distinct from %s",
                (ctx.org.id, number, exclude),
            )
            for row in await cur.fetchall():
                found.add(row, field)
    first, last = _text(data.get("first_name")), _text(data.get("last_name"))
    if not (first or last) and _text(data.get("name")):
        split = split_full_name(_text(data.get("name")))
        first, last = split.first, split.last
    if first or last:
        company_id = data.get("company_id")
        cur = await conn.execute(
            f"select {_PERSON_COLUMNS} from people p where p.organization_id = %s"  # noqa: S608 - fixed columns
            " and p.merged_into_id is null"
            f" and {_NAME_EXPR} = f_unaccent(lower(coalesce(%s, '') || ' ' || coalesce(%s, '')))"
            " and (%s::uuid is null or p.company_id = %s) and p.id is distinct from %s limit 20",
            (ctx.org.id, first, last, company_id, company_id, exclude),
        )
        for row in await cur.fetchall():
            found.add(row, "name")
    ranked = found.ranked()
    company_ids = list({e["row"]["company_id"] for e in ranked if e["row"]["company_id"]})
    companies: dict[UUID, str] = {}
    if company_ids:
        cur = await conn.execute(
            "select id, name from companies where organization_id = %s and id = any(%s)",
            (ctx.org.id, company_ids),
        )
        companies = {row["id"]: row["name"] for row in await cur.fetchall()}
    out = []
    for e in ranked:
        row = e["row"]
        name = " ".join(p for p in (row["first_name"], row["last_name"]) if p)
        company = (
            {"id": str(row["company_id"]), "name": companies.get(row["company_id"])}
            if row["company_id"]
            else None
        )
        out.append(
            {
                "id": str(row["id"]),
                "entity_type": "person",
                "name": name or row["primary_email"],
                "company": company,
                "deleted": row["deleted_at"] is not None,
                "deleted_at": row["deleted_at"].isoformat() if row["deleted_at"] else None,
                "reasons": e["reasons"],
                "strength": e["strength"],
                "score": round(e["score"], 3),
            }
        )
    return out


async def find_duplicate_candidates(
    conn: Connection,
    ctx: OrgContext,
    entity_type: str,
    data: Mapping[str, Any],
    *,
    exclude_id: UUID | None = None,
) -> list[dict[str, Any]]:
    """Up to 5 likely duplicates of `data` in the caller's organization."""
    if entity_type == "company":
        return await _company_candidates(conn, ctx, data, exclude_id)
    if entity_type == "person":
        return await _person_candidates(conn, ctx, data, exclude_id)
    raise ValueError(f"unknown entity type {entity_type!r}")


async def assert_no_unacknowledged(
    conn: Connection,
    ctx: OrgContext,
    entity_type: str,
    data: Mapping[str, Any],
    acknowledged: Collection[UUID | str] | None,
) -> list[dict[str, Any]]:
    """Before creating: 409 `duplicate_candidates` (with the candidates) while a `strong` or
    `soft` candidate is not in `acknowledged`. Returns the acknowledged candidates."""
    candidates = [
        c
        for c in await find_duplicate_candidates(conn, ctx, entity_type, data)
        if c["strength"] != "hard"
    ]
    seen = {str(i) for i in acknowledged or ()}
    if any(c["id"] not in seen for c in candidates):
        raise ApiError(409, "duplicate_candidates", details={"candidates": candidates})
    return candidates


async def log_created_despite(
    conn: Connection,
    ctx: OrgContext,
    entity_type: str,
    record_id: UUID,
    candidates: Sequence[Mapping[str, Any]],
) -> None:
    """ "Skapa ändå": the audit entry with the candidates the creator saw."""
    if not candidates:
        return
    await log_audit(
        conn,
        ctx,
        "records.created_despite_duplicate",
        (entity_type, record_id),
        {"entity_type": entity_type, "candidate_ids": [str(c["id"]) for c in candidates]},
    )


async def with_candidates(
    conn: Connection,
    ctx: OrgContext,
    error: ApiError,
    entity_type: str,
    data: Mapping[str, Any],
    exclude_id: UUID | None = None,
) -> ApiError:
    """A `hard` conflict (`org_number_taken`, `email_taken_deleted`, …) with the
    candidates added, so the form shows the same panel as the live check."""
    candidates = await find_duplicate_candidates(
        conn, ctx, entity_type, data, exclude_id=exclude_id
    )
    error.details = {**(error.details or {}), "candidates": candidates}
    return error
