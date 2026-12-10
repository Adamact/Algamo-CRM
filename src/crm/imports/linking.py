"""Cross-source linking for the import planner (#59): which company a staged contact
belongs to, found in this order:

1. the company part of the same source row (`group_key`);
2. a company of another source in the batch: by the contact's work-email domain, then
   by the normalized "Företag" name;
3. an existing company (crm.dedupe.matcher): by domain, then by name;
4. with "Skapa saknade kunder automatiskt" on (the default): a stub company with the
   name, plus the domain when the email is a work email (never a free-mail one);
5. otherwise none, with the warning `company_not_found`.

A link found only by name carries the warning `linked_by_name` ("Kopplad via namn -
kontrollera"). A company of the batch is named by its primary row's `group_key`, so the
commit (#60) can look up the record that row created or updated.
"""

from collections import defaultdict
from dataclasses import dataclass, field
from typing import TypeVar

from crm.dedupe.match_keys import company_name_key, contact_emails, email_domain
from crm.dedupe.matcher import CompanyIndex, Existing
from crm.imports.plan_rows import Row

T = TypeVar("T")


@dataclass
class CompanyGroup:
    """Company rows of the batch that are one company: the first row (source order, then
    row number) is the primary, the others duplicates of it."""

    primary: Row
    members: list[Row]
    org_number: str | None = None
    domains: set[str] = field(default_factory=set)
    names: set[str] = field(default_factory=set)
    # The existing company the group updates or restores, once planned.
    record: Existing | None = None


@dataclass
class BatchCompanies:
    by_group_key: dict[str, CompanyGroup] = field(default_factory=dict)
    by_org_number: dict[str, CompanyGroup] = field(default_factory=dict)
    by_domain: dict[str, list[CompanyGroup]] = field(default_factory=lambda: defaultdict(list))
    by_name: dict[str, list[CompanyGroup]] = field(default_factory=lambda: defaultdict(list))

    def index(self, group: CompanyGroup) -> None:
        for row in group.members:
            self.by_group_key.setdefault(row.group_key, group)
        if group.org_number:
            self.by_org_number.setdefault(group.org_number, group)
        for domain in group.domains:
            if group not in self.by_domain[domain]:
                self.by_domain[domain].append(group)
        for name in group.names:
            if group not in self.by_name[name]:
                self.by_name[name].append(group)


@dataclass(frozen=True)
class CompanyLink:
    group: CompanyGroup | None = None
    record: Existing | None = None
    by_name: bool = False
    # Nothing found: a stub with this name is needed, or a warning about it.
    stub_name: str | None = None
    stub_domain: str | None = None
    missing_name: str | None = None
    ambiguous_name: str | None = None


def _one(candidates: list[T], name_key: str | None, names_of: dict[int, set[str]]) -> T | None:
    """The single candidate, or the single one whose names include `name_key`."""
    if len(candidates) == 1:
        return candidates[0]
    if name_key:
        named = [c for c in candidates if name_key in names_of.get(id(c), set())]
        if len(named) == 1:
            return named[0]
    return None


def link_company(
    row: Row,
    same_row: CompanyGroup | None,
    batch: BatchCompanies,
    existing: CompanyIndex,
    *,
    ignored: frozenset[str],
    create_missing: bool,
) -> CompanyLink:
    """The company a contact row belongs to (see the module docstring)."""
    if same_row is not None:
        return CompanyLink(group=same_row)
    raw_name = row.values.get("company_name")
    name = str(raw_name).strip() if raw_name else None
    name_key = company_name_key(name)
    domain = next(
        (d for d in (email_domain(e, ignored) for e in contact_emails(row.values)) if d), None
    )

    # 2. Another source of the batch.
    if domain and batch.by_domain.get(domain):
        candidates = batch.by_domain[domain]
        group = _one(candidates, name_key, {id(g): g.names for g in candidates})
        if group is not None:
            return CompanyLink(group=group)
    if name_key and len(batch.by_name.get(name_key, [])) == 1:
        return CompanyLink(group=batch.by_name[name_key][0], by_name=True)

    # 3. An existing company (never one in the Papperskorg).
    if domain:
        live = [r for r in existing.by_domain.get(domain, []) if not r.deleted]
        record = _one(live, name_key, {id(r): {company_name_key(r.name) or ""} for r in live})
        if record is not None:
            return CompanyLink(record=record)
    if name_key:
        live = [r for r in existing.by_name.get(name_key, []) if not r.deleted]
        if len(live) == 1:
            return CompanyLink(record=live[0], by_name=True)
        if len(live) > 1:
            return CompanyLink(ambiguous_name=name)

    # 4. and 5.
    if name and create_missing:
        return CompanyLink(stub_name=name, stub_domain=domain)
    if name:
        return CompanyLink(missing_name=name)
    return CompanyLink()
