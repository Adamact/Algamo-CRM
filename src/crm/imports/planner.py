"""The import planner (#59): what the commit (#60) will do with every staged row. It
writes **only** staging columns (`planned_action`, `match_record_id`, `match_reason`,
`values` links, `issues`, `status`) and the batch's plan summary, never a business table,
history or the audit log.

Per committable row (not excluded, no validation error):

- **in the batch**: rows of one entity with the same strong key (any source) are one
  record. The first (source order, then row number) is the primary; later ones are
  `skip` / `in_batch` (`match_record_id` = the primary row's id) with the info issue
  `in_batch_duplicate`. Values merge "first non-empty wins"; a different non-empty value
  gives the error `in_batch_conflict` on that field, showing both, until the user
  edits, excludes or overrides the row.
- **existing records** (crm.dedupe.matcher): one strong match → `update` (or
  `restore_and_update` for a record in the Papperskorg when `restore_deleted` is on,
  else `skip` / `deleted`); strong matches to two records → error `ambiguous_match` until
  the user picks; only weak matches → `create` with the warning `possible_duplicate`.
- **links** (crm.imports.linking): contacts to companies, deals to their row's company
  and contact; stub companies for unknown names ("Skapas automatiskt").
- **overrides** ("Skapa ny", "Uppdatera befintlig…", "Hoppa över"): a row with
  `action_overridden` keeps the user's choice (`match_reason` `user`) on every run.

Company keys: org.nr strong; domain strong unless both sides have different org.nr (a
corporate group), then weak; name weak. Contact keys: email and LinkedIn strong; name at
the same company weak. Deal keys: name at the same company, weak.
"""

from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from psycopg.types.json import Jsonb

from crm.core.errors import ApiError
from crm.dedupe import matcher
from crm.dedupe.match_keys import (
    CompanyKeys,
    ContactKeys,
    company_keys,
    company_name_key,
    contact_emails,
    contact_keys,
    deal_name_key,
    domain_key,
    email_domain,
    org_number_key,
    person_name_key,
)
from crm.dedupe.matcher import CompanyIndex, Existing, PersonIndex
from crm.dedupe.settings import ignored_domains_for
from crm.imports import staging
from crm.imports.linking import BatchCompanies, CompanyGroup, CompanyLink, link_company
from crm.imports.plan_rows import (
    LINK_KEYS,
    STUB_PREFIX,
    Plan,
    Row,
    Stub,
    is_plan_issue,
)
from crm.imports.update_policy import DEFAULT_POLICY, EMAIL_FIELDS, NOT_FIELDS, Policy, is_empty
from crm.tenant.tx import Connection

PLANNABLE = ("draft", "planned")
# More committable rows than this are planned by the worker job `analyze_import_batch`.
SYNC_LIMIT = 2000


@dataclass(frozen=True)
class Options:
    update_policy: Policy = DEFAULT_POLICY
    create_missing_companies: bool = True
    restore_deleted: bool = True
    # "Leadkälla för nya företag" (#274), e.g. "OpenOutreach" for its lead lists.
    new_company_lead_source: str | None = None

    @classmethod
    def of(cls, options: Mapping[str, Any] | None) -> "Options":
        options = options or {}
        policy = options.get("update_policy")
        return cls(
            update_policy=policy if policy in ("fill_empty", "overwrite") else DEFAULT_POLICY,
            create_missing_companies=options.get("create_missing_companies") is not False,
            restore_deleted=options.get("restore_deleted") is not False,
            new_company_lead_source=options.get("new_company_lead_source") or None,
        )


@dataclass
class ContactGroup:
    primary: Row
    members: list[Row]
    emails: list[str] = field(default_factory=list)
    linkedin: set[str] = field(default_factory=set)


@dataclass(frozen=True)
class Lookups:
    """Every key the planner needs looked up among existing records."""

    org_numbers: frozenset[str]
    domains: frozenset[str]
    names: frozenset[str]
    emails: frozenset[str]
    linkedin: frozenset[str]
    overrides: dict[str, frozenset[UUID]]


def same_value(entity: str, field_name: str, a: Any, b: Any) -> bool:
    """Two non-empty values of a field that mean the same thing ("Exempel AB" and
    "Exempel Aktiebolag", "Åsa" and "Asa", two spellings of one org.nr)."""
    if entity == "company" and field_name == "name":
        return company_name_key(a) == company_name_key(b)
    if field_name in ("first_name", "last_name"):
        return person_name_key(a, None) == person_name_key(b, None)
    if field_name == "org_number":
        return org_number_key(a) == org_number_key(b)
    if field_name in ("website_url", "domain"):
        return (domain_key(a) or str(a)) == (domain_key(b) or str(b))
    return str(a).strip().casefold() == str(b).strip().casefold()


def merged_values(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """The values of one record from its rows' values, primary first: the first non-empty
    value of each field wins; email addresses are joined (the primary's first); the
    import notes are joined line by line."""
    merged: dict[str, Any] = {}
    notes: list[str] = []
    for values in rows:
        for name, value in values.items():
            if name in LINK_KEYS or name in EMAIL_FIELDS or is_empty(value):
                continue
            if name == "import_note":
                if str(value) not in notes:
                    notes.append(str(value))
            else:
                merged.setdefault(name, value)
    emails = [e for values in rows for e in contact_emails(values)]
    unique = list(dict.fromkeys(emails))
    if unique:
        merged["email"] = unique[0]
        if len(unique) > 1:
            merged["extra_email"] = unique[1:]
    if notes:
        merged["import_note"] = "\n".join(notes)
    return merged


class Planner:
    """The pure part of planning: give it the rows, then the lookups' results."""

    def __init__(
        self, rows: Iterable[Row], options: Options, ignored: frozenset[str] = frozenset()
    ) -> None:
        self.rows = sorted(rows, key=lambda r: r.order)
        self.options = options
        self.ignored = ignored
        self.plans: dict[UUID, Plan] = {row.id: Plan() for row in self.rows}
        self.by_group: dict[str, dict[str, Row]] = defaultdict(dict)
        for row in self.rows:
            if row.committable:
                self.by_group[row.group_key].setdefault(row.entity, row)
        self.batch = BatchCompanies()
        self.company_groups: list[CompanyGroup] = []
        self.contact_groups: list[ContactGroup] = []
        self.company_keys: dict[UUID, CompanyKeys] = {}
        self.contact_keys: dict[UUID, ContactKeys] = {}
        self.links: dict[UUID, CompanyLink] = {}
        self.stubs: dict[str, Stub] = {}
        self.override_records: dict[UUID, Existing] = {}
        # An existing record → the first row of the batch that updates it.
        self.updating: dict[UUID, Row] = {}
        self._group_companies()
        self._group_contacts()

    # --- in the batch ------------------------------------------------------------------

    def committable(self, entity: str) -> list[Row]:
        return [row for row in self.rows if row.entity == entity and row.committable]

    def _work_emails(self, row: Row) -> list[str]:
        contact = self.by_group.get(row.group_key, {}).get("contact")
        return list(contact_emails(contact.values)) if contact else []

    def _company_target(self, keys: CompanyKeys) -> tuple[CompanyGroup | None, Row | None]:
        """The group a company row joins by a strong key, or the primary of a group it
        only resembles (weak)."""
        if keys.org_number and keys.org_number in self.batch.by_org_number:
            return self.batch.by_org_number[keys.org_number], None
        weak: Row | None = None
        if keys.domain:
            candidates = self.batch.by_domain.get(keys.domain, [])
            compatible = [g for g in candidates if not keys.conflicts_with(g.org_number)]
            if len(compatible) == 1:
                return compatible[0], None
            if candidates:
                weak = candidates[0].primary
        if weak is None and keys.name and self.batch.by_name.get(keys.name):
            weak = self.batch.by_name[keys.name][0].primary
        return None, weak

    def _group_companies(self) -> None:
        for row in self.committable("company"):
            keys = company_keys(row.values, self.ignored, self._work_emails(row))
            self.company_keys[row.id] = keys
            group, weak = (None, None) if row.overridden else self._company_target(keys)
            if group is None:
                group = CompanyGroup(primary=row, members=[row])
                self.company_groups.append(group)
                if weak is not None:
                    self.plans[row.id].add(
                        "possible_duplicate",
                        "warning",
                        name=str(weak.values.get("name") or ""),
                        **weak.where(),
                    )
            else:
                group.members.append(row)
            if keys.org_number and not group.org_number:
                group.org_number = keys.org_number
            if keys.domain:
                group.domains.add(keys.domain)
            if keys.name:
                group.names.add(keys.name)
            self.batch.index(group)
        for group in self.company_groups:
            self._mark_duplicates(group.primary, group.members)

    def _group_contacts(self) -> None:
        by_email: dict[str, ContactGroup] = {}
        by_linkedin: dict[str, ContactGroup] = {}
        for row in self.committable("contact"):
            keys = contact_keys(row.values)
            self.contact_keys[row.id] = keys
            group = None
            if not row.overridden:
                group = next((by_email[e] for e in keys.emails if e in by_email), None)
                if group is None and keys.linkedin:
                    group = by_linkedin.get(keys.linkedin)
            if group is None:
                group = ContactGroup(primary=row, members=[row])
                self.contact_groups.append(group)
            else:
                group.members.append(row)
            for email in keys.emails:
                by_email.setdefault(email, group)
                if email not in group.emails:
                    group.emails.append(email)
            if keys.linkedin:
                by_linkedin.setdefault(keys.linkedin, group)
                group.linkedin.add(keys.linkedin)
        for group in self.contact_groups:
            self._mark_duplicates(group.primary, group.members)

    def _mark_duplicates(self, primary: Row, members: Sequence[Row]) -> None:
        """Later rows of a group: `skip`, and `in_batch_conflict` where a value differs."""
        seen: dict[str, tuple[Any, Row]] = {}
        for row in members:
            if row is not primary:
                plan = self.plans[row.id]
                plan.action, plan.reason, plan.record_id = "skip", "in_batch", primary.id
                plan.add("in_batch_duplicate", "info", **primary.where())
            for name, value in row.values.items():
                if name in NOT_FIELDS or name in EMAIL_FIELDS or is_empty(value):
                    continue
                if name not in seen:
                    seen[name] = (value, row)
                    continue
                other, origin = seen[name]
                if row is not primary and not same_value(row.entity, name, other, value):
                    self.plans[row.id].add(
                        "in_batch_conflict", "error", name, other=other, **origin.where()
                    )

    # --- what to look up ---------------------------------------------------------------

    def lookups(self) -> Lookups:
        org_numbers: set[str] = set()
        domains: set[str] = set()
        names: set[str] = set()
        for group in self.company_groups:
            if group.org_number:
                org_numbers.add(group.org_number)
            domains |= group.domains
            names |= group.names
        emails: set[str] = set()
        linkedin: set[str] = set()
        for row in self.committable("contact"):
            keys = self.contact_keys[row.id]
            emails.update(keys.emails)
            if keys.linkedin:
                linkedin.add(keys.linkedin)
            domains.update(d for d in (email_domain(e, self.ignored) for e in keys.emails) if d)
            name = company_name_key(row.values.get("company_name"))
            if name:
                names.add(name)
        overrides: dict[str, set[UUID]] = defaultdict(set)
        for row in self.rows:
            if row.committable and row.override_action == "update" and row.override_record:
                overrides["person" if row.entity == "contact" else row.entity].add(
                    row.override_record
                )
        return Lookups(
            frozenset(org_numbers),
            frozenset(domains),
            frozenset(names),
            frozenset(emails),
            frozenset(linkedin),
            {k: frozenset(v) for k, v in overrides.items()},
        )

    # --- deciding ----------------------------------------------------------------------

    def _override(self, row: Row) -> Existing | None:
        plan = self.plans[row.id]
        plan.reason = "user"
        if row.override_action == "create":
            plan.action = "create"
        elif row.override_action == "skip":
            plan.action = "skip"
        else:
            record = self.override_records.get(row.override_record or UUID(int=0))
            if record is None:
                plan.action, plan.reason = None, None
                plan.add("override_record_missing", "error")
                return None
            plan.action = "restore_and_update" if record.deleted else "update"
            plan.record_id = record.id
            self.updating.setdefault(record.id, row)
            return record
        return None

    def _decide(
        self,
        row: Row,
        strong: Mapping[UUID, tuple[Existing, str]],
        weak: Iterable[Existing],
    ) -> Existing | None:
        """Sets the row's action from its matches; the existing record it updates."""
        plan = self.plans[row.id]
        if len(strong) > 1:
            plan.add(
                "ambiguous_match",
                "error",
                candidates=[
                    {"id": str(r.id), "name": r.name, "reason": reason}
                    for r, reason in strong.values()
                ],
            )
            return None
        if strong:
            record, reason = next(iter(strong.values()))
            earlier = self.updating.get(record.id)
            if earlier is not None and earlier is not row:
                plan.action, plan.reason, plan.record_id = "skip", "in_batch", earlier.id
                plan.add("in_batch_duplicate", "info", **earlier.where())
                return None
            self.updating[record.id] = row
            plan.record_id, plan.reason = record.id, reason
            if not record.deleted:
                plan.action = "update"
            elif self.options.restore_deleted:
                plan.action = "restore_and_update"
            else:
                plan.action, plan.reason = "skip", "deleted"
            return record if plan.action != "skip" else None
        plan.action = "create"
        resembles = next((r for r in weak if r.id not in strong), None)
        if resembles is not None:
            plan.add(
                "possible_duplicate", "warning", record_id=str(resembles.id), name=resembles.name
            )
        return None

    def plan_companies(self, companies: CompanyIndex) -> None:
        for group in self.company_groups:
            row = group.primary
            if row.overridden:
                group.record = self._override(row)
                continue
            strong: dict[UUID, tuple[Existing, str]] = {}
            weak: list[Existing] = []
            if group.org_number and group.org_number in companies.by_org_number:
                found = companies.by_org_number[group.org_number]
                strong[found.id] = (found, "org_number")
            for domain in sorted(group.domains):
                for found in companies.by_domain.get(domain, []):
                    if (
                        group.org_number
                        and found.org_number
                        and found.org_number != (group.org_number)
                    ):
                        weak.append(found)
                    else:
                        strong.setdefault(found.id, (found, "domain"))
            for name in sorted(group.names):
                weak.extend(companies.by_name.get(name, []))
            group.record = self._decide(row, strong, weak)

    def link(self, companies: CompanyIndex) -> None:
        """Contacts to companies, deals to their row's company and contact."""
        for row in self.committable("contact"):
            if self.plans[row.id].reason == "in_batch":
                continue  # a duplicate: its primary carries the link
            same_row = self.batch.by_group_key.get(row.group_key)
            if "company" not in self.by_group.get(row.group_key, {}):
                same_row = None
            found = link_company(
                row,
                same_row,
                self.batch,
                companies,
                ignored=self.ignored,
                create_missing=self.options.create_missing_companies,
            )
            self.links[row.id] = found
            plan = self.plans[row.id]
            if found.group is not None:
                plan.links["company_group_key"] = found.group.primary.group_key
            elif found.record is not None:
                plan.links["company_id"] = str(found.record.id)
            elif found.stub_name:
                plan.links["company_group_key"] = self._stub(row, found).group_key
            elif found.missing_name:
                plan.add("company_not_found", "warning", "company_name", name=found.missing_name)
            elif found.ambiguous_name:
                plan.add("company_ambiguous", "warning", "company_name", name=found.ambiguous_name)
            if found.by_name:
                plan.add("linked_by_name", "warning", "company_name")
        contact_group_of = {
            member.id: group for group in self.contact_groups for member in group.members
        }
        for row in self.committable("deal"):
            plan = self.plans[row.id]
            parts = self.by_group.get(row.group_key, {})
            company = parts.get("company")
            if company is not None and company.group_key in self.batch.by_group_key:
                group = self.batch.by_group_key[company.group_key]
                plan.links["company_group_key"] = group.primary.group_key
            contact = parts.get("contact")
            if contact is not None and contact.id in contact_group_of:
                plan.links["contact_group_key"] = contact_group_of[contact.id].primary.group_key

    def _stub(self, row: Row, found: CompanyLink) -> Stub:
        name = found.stub_name or ""
        key = company_name_key(name) or name.casefold()
        stub = self.stubs.get(key)
        if stub is None:
            values: dict[str, Any] = {"name": name}
            if found.stub_domain:
                values["website_url"] = found.stub_domain
            stub = Stub(f"{STUB_PREFIX}{key}", row.source_id, row.number, values)
            self.stubs[key] = stub
        elif found.stub_domain and "website_url" not in stub.values:
            stub.values["website_url"] = found.stub_domain
        return stub

    def _existing_company(self, row: Row) -> UUID | None:
        """The existing company a contact or deal row is linked to, if any."""
        if row.entity == "contact":
            found = self.links.get(row.id)
            if found is None:
                return None
            if found.record is not None:
                return found.record.id
            if found.group is not None and found.group.record is not None:
                return found.group.record.id
            return None
        company = self.by_group.get(row.group_key, {}).get("company")
        group = self.batch.by_group_key.get(company.group_key) if company else None
        return group.record.id if group and group.record else None

    def existing_company_ids(self) -> set[UUID]:
        ids = set()
        for row in self.committable("contact") + self.committable("deal"):
            found = self._existing_company(row)
            if found is not None:
                ids.add(found)
        return ids

    def _company_ref(self, row: Row) -> str | None:
        links = self.plans[row.id].links
        return links.get("company_group_key") or links.get("company_id")

    def plan_contacts(
        self, people: PersonIndex, by_name: Mapping[tuple[UUID, str], list[Existing]]
    ) -> None:
        named: dict[tuple[str, str], Row] = {}
        for group in self.contact_groups:
            row = group.primary
            if row.overridden:
                self._override(row)
                continue
            strong: dict[UUID, tuple[Existing, str]] = {}
            for email in group.emails:
                if email in people.by_email:
                    found = people.by_email[email]
                    strong.setdefault(found.id, (found, "email"))
            for slug in sorted(group.linkedin):
                for found in people.by_linkedin.get(slug, []):
                    strong.setdefault(found.id, (found, "linkedin"))
            name = self.contact_keys[row.id].name
            company = self._existing_company(row)
            weak = by_name.get((company, name), []) if company and name else []
            self._decide(row, strong, weak)
            ref = self._company_ref(row)
            if self.plans[row.id].action == "create" and ref and name:
                first = named.setdefault((ref, name), row)
                if first is not row:
                    self.plans[row.id].add(
                        "possible_duplicate",
                        "warning",
                        name=" ".join(
                            str(first.values.get(f) or "") for f in ("first_name", "last_name")
                        ).strip(),
                        **first.where(),
                    )

    def plan_deals(self, by_name: Mapping[tuple[UUID, str], list[Existing]]) -> None:
        named: dict[tuple[str, str], Row] = {}
        for row in self.committable("deal"):
            if row.overridden:
                self._override(row)
                continue
            key = deal_name_key(row.values.get("name"))
            company = self._existing_company(row)
            weak = by_name.get((company, key), []) if company and key else []
            self._decide(row, {}, weak)
            ref = self._company_ref(row)
            if key and ref:
                first = named.setdefault((ref, key), row)
                if first is not row:
                    self.plans[row.id].add(
                        "possible_duplicate",
                        "warning",
                        name=str(first.values.get("name") or ""),
                        **first.where(),
                    )


# --- the database side -------------------------------------------------------------------


def _row(record: Mapping[str, Any]) -> Row:
    values = {k: v for k, v in (record["values"] or {}).items() if k not in LINK_KEYS}
    issues = [i for i in (record["issues"] or []) if not is_plan_issue(i)]
    overridden = bool(record["action_overridden"])
    action = record["planned_action"] if overridden else None
    if overridden and action in ("update", "restore_and_update"):
        action = "update"
    return Row(
        id=record["id"],
        source_id=record["source_id"],
        position=int(record["position"]),
        file_name=record["file_name"],
        sheet_name=record["sheet_name"],
        number=int(record["source_row_number"]),
        entity=record["entity_type"],
        group_key=record["group_key"],
        values=values,
        issues=issues,
        excluded=record["status"] == "excluded",
        override_action=action,
        override_record=record["match_record_id"] if action == "update" else None,
    )


async def _batch_for_planning(conn: Connection, org_id: UUID, batch_id: UUID) -> dict[str, Any]:
    cur = await conn.execute(
        "select id, status, options from import_batches"
        " where organization_id = %s and id = %s for update",
        (org_id, batch_id),
    )
    batch = await cur.fetchone()
    if batch is None:
        raise ApiError(404, "not_found")
    if batch["status"] not in PLANNABLE:
        raise ApiError(409, "import_not_editable")
    return dict(batch)


async def _load(conn: Connection, org_id: UUID, batch_id: UUID) -> tuple[list[Row], dict]:
    """The batch's rows (stubs of an earlier run aside) and the stubs' kept state."""
    cur = await conn.execute(
        "select r.id, r.source_id, r.source_row_number, r.entity_type, r.group_key,"
        " r.values, r.issues, r.status, r.planned_action, r.action_overridden,"
        " r.match_record_id, s.position, s.file_name, s.sheet_name"
        " from import_rows r join import_sources s"
        " on s.organization_id = r.organization_id and s.id = r.source_id"
        " where r.organization_id = %s and r.batch_id = %s and r.status <> 'committed'",
        (org_id, batch_id),
    )
    rows: list[Row] = []
    stubs: dict[str, dict[str, Any]] = {}
    for record in await cur.fetchall():
        if record["group_key"].startswith(STUB_PREFIX):
            stubs[record["group_key"]] = dict(record)
        else:
            rows.append(_row(record))
    return rows, stubs


async def count_plannable(conn: Connection, org_id: UUID, batch_id: UUID) -> int:
    cur = await conn.execute(
        "select count(*) as n from import_rows where organization_id = %s and batch_id = %s"
        " and status in ('valid', 'warning', 'error')",
        (org_id, batch_id),
    )
    row = await cur.fetchone()
    return int(row["n"]) if row else 0


async def plan(conn: Connection, org_id: UUID, batch_id: UUID) -> dict[str, Any]:
    """Plan the batch (status `draft` or `planned`) and store the plan; the summary."""
    batch = await _batch_for_planning(conn, org_id, batch_id)
    options = Options.of(batch["options"])
    ignored = await ignored_domains_for(conn, org_id)
    rows, old_stubs = await _load(conn, org_id, batch_id)
    planner = Planner(rows, options, ignored)

    wanted = planner.lookups()
    companies = await matcher.find_companies(
        conn,
        org_id,
        org_numbers=wanted.org_numbers,
        domains=wanted.domains,
        names=wanted.names,
        ignored=ignored,
    )
    people = await matcher.find_people(conn, org_id, emails=wanted.emails, linkedin=wanted.linkedin)
    for entity, ids in wanted.overrides.items():
        found = await matcher.find_records(conn, org_id, entity, sorted(ids))  # type: ignore[arg-type]
        planner.override_records.update(found)

    planner.plan_companies(companies)
    planner.link(companies)
    company_ids = planner.existing_company_ids()
    planner.plan_contacts(people, await matcher.people_at_companies(conn, org_id, company_ids))
    planner.plan_deals(await matcher.deals_at_companies(conn, org_id, company_ids))

    await _store(conn, org_id, batch_id, planner, old_stubs)
    summary = summarize(planner)
    await conn.execute(
        "update import_batches set status = 'planned', planned_at = now(), counts = %s,"
        " progress = '{}', last_activity_at = now() where organization_id = %s and id = %s",
        (Jsonb({"plan": summary}), org_id, batch_id),
    )
    return summary


def summarize(planner: Planner) -> dict[str, Any]:
    """`by_action` (stub companies counted as creates), `by_entity` (`{entity: {action: n}}`,
    stubs not included: "Det här kommer att hända", #60), `blocked` and `stubs`."""
    actions: Counter[str] = Counter()
    by_entity: dict[str, Counter[str]] = {}
    blocked = 0
    for row in planner.rows:
        found = planner.plans[row.id]
        if not row.committable:
            continue
        if any(i["severity"] == "error" for i in found.issues):
            blocked += 1
        elif found.action:
            actions[found.action] += 1
            by_entity.setdefault(row.entity, Counter())[found.action] += 1
    actions["create"] += len(planner.stubs)
    return {
        "by_action": dict(actions),
        "by_entity": {entity: dict(counts) for entity, counts in by_entity.items()},
        "blocked": blocked,
        "stubs": len(planner.stubs),
    }


async def _store(
    conn: Connection,
    org_id: UUID,
    batch_id: UUID,
    planner: Planner,
    old_stubs: Mapping[str, Mapping[str, Any]],
) -> None:
    params = []
    for row in planner.rows:
        found = planner.plans[row.id]
        issues = row.issues + found.issues
        status = "excluded" if row.excluded else staging.status_of(issues)
        params.append(
            (
                Jsonb({**row.values, **found.links}),
                Jsonb(issues),
                status,
                found.action if row.committable else None,
                found.record_id if row.committable else None,
                found.reason if row.committable else None,
                org_id,
                row.id,
            )
        )
    async with conn.cursor() as cur:
        await cur.executemany(
            "update import_rows set values = %s, issues = %s, status = %s, planned_action = %s,"
            " match_record_id = %s, match_reason = %s, updated_at = now()"
            " where organization_id = %s and id = %s",
            params,
        )
    await conn.execute(
        "delete from import_rows where organization_id = %s and batch_id = %s"
        " and group_key like %s",
        (org_id, batch_id, f"{STUB_PREFIX}%"),
    )
    stubs = []
    for stub in planner.stubs.values():
        values, issues = staging.validate("company", stub.values)
        kept = old_stubs.get(stub.group_key)
        excluded = bool(kept and kept["status"] == "excluded")
        stubs.append(
            (
                org_id,
                batch_id,
                stub.source_id,
                stub.number,
                stub.group_key,
                Jsonb(values),
                Jsonb(issues),
                "excluded" if excluded else staging.status_of(issues),
                "create",
                "stub",
            )
        )
    if stubs:
        async with conn.cursor() as cur:
            await cur.executemany(
                "insert into import_rows (organization_id, batch_id, source_id,"
                " source_row_number, entity_type, group_key, values, issues, status,"
                " planned_action, match_reason)"
                " values (%s, %s, %s, %s, 'company', %s, %s, %s, %s, %s, %s)",
                stubs,
            )
