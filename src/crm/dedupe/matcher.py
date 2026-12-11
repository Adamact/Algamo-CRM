"""Batched lookups of match keys among existing records (#59).

The single-record duplicate check (#42, crm.kunder.duplicates) asks a few queries for
one form. An import asks for thousands of rows at once, so this module looks up a whole
set of keys per query (`… and org_number = any(%s)`), in chunks, and returns indexes the
planner reads from memory. Every query filters on the organization as well as through
row-level security (R3).

Soft-deleted records are found too (`deleted`: the planner can restore them). A record
merged into another (#62) is never a target: the lookup follows `merged_into_id` to the
surviving record.

    companies = await find_companies(conn, org_id, org_numbers=..., domains=..., names=...)
    companies.by_org_number["5560360793"]  # Existing(id=..., name="Exempel AB", ...)
"""

from collections import defaultdict
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal
from uuid import UUID

from crm.dedupe.match_keys import (
    deal_name_key,
    domain_key,
    linkedin_key,
    person_name_key,
)
from crm.tenant.tx import Connection

# Keys per query: large enough to keep the number of round trips low for 10 000 rows,
# small enough to keep each array parameter modest.
CHUNK = 2000
# A merge chain longer than this is a data error; stop following it.
MAX_MERGE_DEPTH = 10

EntityType = Literal["company", "person", "deal"]


@dataclass(frozen=True)
class Existing:
    """An existing record a key points to (the survivor, if it was merged)."""

    id: UUID
    entity_type: EntityType
    name: str
    deleted: bool
    org_number: str | None = None
    domain: str | None = None
    company_id: UUID | None = None


@dataclass
class CompanyIndex:
    by_org_number: dict[str, Existing] = field(default_factory=dict)
    by_domain: dict[str, list[Existing]] = field(default_factory=lambda: defaultdict(list))
    by_name: dict[str, list[Existing]] = field(default_factory=lambda: defaultdict(list))


@dataclass
class PersonIndex:
    by_email: dict[str, Existing] = field(default_factory=dict)
    by_linkedin: dict[str, list[Existing]] = field(default_factory=lambda: defaultdict(list))


def _chunks(values: Iterable[str]) -> Iterable[list[str]]:
    items = sorted({v for v in values if v})
    for start in range(0, len(items), CHUNK):
        yield items[start : start + CHUNK]


def _add_unique(index: dict[str, list[Existing]], key: str, record: Existing) -> None:
    if all(item.id != record.id for item in index[key]):
        index[key].append(record)


async def _survivors(
    conn: Connection, org_id: UUID, table: Literal["companies", "people"], ids: Collection[UUID]
) -> dict[UUID, UUID]:
    """`{merged id: surviving id}` for the given ids that were merged into another."""
    resolved: dict[UUID, UUID] = {}
    pending = {i: i for i in ids}  # original id -> current id along its chain
    for _ in range(MAX_MERGE_DEPTH):
        if not pending:
            break
        cur = await conn.execute(
            f"select id, merged_into_id from {table}"  # noqa: S608 - fixed table name
            " where organization_id = %s and id = any(%s) and merged_into_id is not null",
            (org_id, list(set(pending.values()))),
        )
        next_of = {row["id"]: row["merged_into_id"] for row in await cur.fetchall()}
        still: dict[UUID, UUID] = {}
        for original, current in pending.items():
            if current in next_of:
                still[original] = next_of[current]
            elif current != original:
                resolved[original] = current
        pending = still
    return resolved


_COMPANY_COLUMNS = "c.id, c.name, c.org_number, c.domain, c.deleted_at, c.merged_into_id"


def _company(row: dict[str, Any]) -> Existing:
    return Existing(
        id=row["id"],
        entity_type="company",
        name=row["name"],
        deleted=row["deleted_at"] is not None,
        org_number=row["org_number"],
        domain=(row["domain"] or "").lower() or None,
    )


async def _companies_by_id(conn: Connection, org_id: UUID, ids: Collection[UUID]) -> dict:
    if not ids:
        return {}
    cur = await conn.execute(
        f"select {_COMPANY_COLUMNS} from companies c"  # noqa: S608 - fixed columns
        " where c.organization_id = %s and c.id = any(%s)",
        (org_id, list(ids)),
    )
    return {row["id"]: _company(row) for row in await cur.fetchall()}


async def find_companies(
    conn: Connection,
    org_id: UUID,
    *,
    org_numbers: Iterable[str] = (),
    domains: Iterable[str] = (),
    names: Iterable[str] = (),
    ignored: Collection[str] = (),
) -> CompanyIndex:
    """Existing companies (soft-deleted included) by organisationsnummer (10 digits),
    lowercase domain and normalized name. A domain the organization ignores, or a
    free-mail one, is never looked up."""
    rows: list[tuple[str, str, dict[str, Any]]] = []
    for chunk in _chunks(org_numbers):
        cur = await conn.execute(
            f"select {_COMPANY_COLUMNS} from companies c"  # noqa: S608 - fixed columns
            " where c.organization_id = %s and c.org_number = any(%s)",
            (org_id, chunk),
        )
        rows += [("org_number", row["org_number"], row) for row in await cur.fetchall()]
    wanted = [d for d in (domain_key(d, ignored) for d in domains) if d]
    for chunk in _chunks(wanted):
        cur = await conn.execute(
            f"select {_COMPANY_COLUMNS} from companies c"  # noqa: S608 - fixed columns
            " where c.organization_id = %s and lower(c.domain) = any(%s)",
            (org_id, chunk),
        )
        rows += [("domain", row["domain"].lower(), row) for row in await cur.fetchall()]
    for chunk in _chunks(names):
        cur = await conn.execute(
            f"select {_COMPANY_COLUMNS}, f_normalize_company_name(c.name) as name_key"  # noqa: S608 - fixed columns
            " from companies c where c.organization_id = %s"
            " and f_normalize_company_name(c.name) = any(%s)",
            (org_id, chunk),
        )
        rows += [("name", row["name_key"], row) for row in await cur.fetchall()]

    merged = {row["id"] for _, _, row in rows if row["merged_into_id"]}
    survivors = await _survivors(conn, org_id, "companies", merged)
    survivor_records = await _companies_by_id(conn, org_id, set(survivors.values()))
    index = CompanyIndex()
    for kind, key, row in rows:
        record = _company(row)
        if row["id"] in survivors:
            found = survivor_records.get(survivors[row["id"]])
            if found is None:
                continue
            record = found
        elif row["merged_into_id"]:
            continue  # a broken or too long chain: never a target
        if kind == "org_number":
            index.by_org_number.setdefault(key, record)
        elif kind == "domain":
            _add_unique(index.by_domain, key, record)
        else:
            _add_unique(index.by_name, key, record)
    return index


_PERSON_COLUMNS = (
    "p.id, p.first_name, p.last_name, p.company_id, p.linkedin_url, p.deleted_at, p.merged_into_id"
)


def _person(row: dict[str, Any]) -> Existing:
    name = " ".join(part for part in (row["first_name"], row["last_name"]) if part)
    return Existing(
        id=row["id"],
        entity_type="person",
        name=name or "",
        deleted=row["deleted_at"] is not None,
        company_id=row["company_id"],
    )


async def _people_by_id(conn: Connection, org_id: UUID, ids: Collection[UUID]) -> dict:
    if not ids:
        return {}
    cur = await conn.execute(
        f"select {_PERSON_COLUMNS} from people p"  # noqa: S608 - fixed columns
        " where p.organization_id = %s and p.id = any(%s)",
        (org_id, list(ids)),
    )
    return {row["id"]: _person(row) for row in await cur.fetchall()}


async def find_people(
    conn: Connection,
    org_id: UUID,
    *,
    emails: Iterable[str] = (),
    linkedin: Iterable[str] = (),
) -> PersonIndex:
    """Existing contacts (soft-deleted included) by any of their email addresses
    (lowercase) and by LinkedIn profile slug."""
    rows: list[tuple[str, str, dict[str, Any]]] = []
    for chunk in _chunks(emails):
        cur = await conn.execute(
            f"select {_PERSON_COLUMNS}, e.email from person_emails e"  # noqa: S608 - fixed columns
            " join people p on p.id = e.person_id and p.organization_id = e.organization_id"
            " where e.organization_id = %s and e.email = any(%s) and e.deleted_at is null",
            (org_id, chunk),
        )
        rows += [("email", row["email"].lower(), row) for row in await cur.fetchall()]
    slugs = list(_chunks(linkedin))
    if slugs:
        # No index on the slug: one pass over the organization's contacts with a profile.
        cur = await conn.execute(
            f"select {_PERSON_COLUMNS} from people p"  # noqa: S608 - fixed columns
            " where p.organization_id = %s and p.linkedin_url is not null",
            (org_id,),
        )
        wanted = {slug for chunk in slugs for slug in chunk}
        for row in await cur.fetchall():
            slug = linkedin_key(row["linkedin_url"])
            if slug in wanted:
                rows.append(("linkedin", slug, row))

    merged = {row["id"] for _, _, row in rows if row["merged_into_id"]}
    survivors = await _survivors(conn, org_id, "people", merged)
    survivor_records = await _people_by_id(conn, org_id, set(survivors.values()))
    index = PersonIndex()
    for kind, key, row in rows:
        record = _person(row)
        if row["id"] in survivors:
            found = survivor_records.get(survivors[row["id"]])
            if found is None:
                continue
            record = found
        elif row["merged_into_id"]:
            continue
        if kind == "email":
            index.by_email.setdefault(key, record)
        else:
            _add_unique(index.by_linkedin, key, record)
    return index


async def people_at_companies(
    conn: Connection, org_id: UUID, company_ids: Collection[UUID]
) -> dict[tuple[UUID, str], list[Existing]]:
    """Live contacts of the given companies by `(company id, name key)`: the weak
    "same name at the same company" key."""
    found: dict[tuple[UUID, str], list[Existing]] = defaultdict(list)
    ids = sorted({str(i) for i in company_ids})
    for start in range(0, len(ids), CHUNK):
        cur = await conn.execute(
            f"select {_PERSON_COLUMNS} from people p"  # noqa: S608 - fixed columns
            " where p.organization_id = %s and p.company_id = any(%s::uuid[])"
            " and p.merged_into_id is null and p.deleted_at is null",
            (org_id, ids[start : start + CHUNK]),
        )
        for row in await cur.fetchall():
            key = person_name_key(row["first_name"], row["last_name"])
            if key:
                found[(row["company_id"], key)].append(_person(row))
    return found


async def deals_at_companies(
    conn: Connection, org_id: UUID, company_ids: Collection[UUID]
) -> dict[tuple[UUID, str], list[Existing]]:
    """Live deals of the given companies by `(company id, deal name key)` (weak)."""
    found: dict[tuple[UUID, str], list[Existing]] = defaultdict(list)
    ids = sorted({str(i) for i in company_ids})
    for start in range(0, len(ids), CHUNK):
        cur = await conn.execute(
            "select d.id, d.name, d.company_id, d.deleted_at from deals d"
            " where d.organization_id = %s and d.company_id = any(%s::uuid[])"
            " and d.deleted_at is null",
            (org_id, ids[start : start + CHUNK]),
        )
        for row in await cur.fetchall():
            key = deal_name_key(row["name"])
            if key:
                found[(row["company_id"], key)].append(
                    Existing(
                        id=row["id"],
                        entity_type="deal",
                        name=row["name"],
                        deleted=False,
                        company_id=row["company_id"],
                    )
                )
    return found


async def find_records(
    conn: Connection, org_id: UUID, entity_type: EntityType, ids: Sequence[UUID]
) -> dict[UUID, Existing]:
    """Records of one type by id, in the organization only (the "Uppdatera befintlig…"
    picker's choice). Merged ones are left out."""
    if not ids:
        return {}
    if entity_type == "company":
        records = await _companies_by_id(conn, org_id, ids)
        merged = await _survivors(conn, org_id, "companies", ids)
        return {k: v for k, v in records.items() if k not in merged}
    if entity_type == "person":
        records = await _people_by_id(conn, org_id, ids)
        merged = await _survivors(conn, org_id, "people", ids)
        return {k: v for k, v in records.items() if k not in merged}
    cur = await conn.execute(
        "select id, name, company_id, deleted_at from deals"
        " where organization_id = %s and id = any(%s)",
        (org_id, list(ids)),
    )
    return {
        row["id"]: Existing(
            id=row["id"],
            entity_type="deal",
            name=row["name"],
            deleted=row["deleted_at"] is not None,
            company_id=row["company_id"],
        )
        for row in await cur.fetchall()
    }
