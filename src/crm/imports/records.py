"""Staged values and business records side by side (#59, #60): the current values of an
existing record keyed like staged fields (for the diff and the commit), and the staged
values of a row as the KUN services take them.

Staged fields are the import targets (crm.imports.targets): mostly the services' own
column names, plus `owner` (the record's Ansvarig, `owner_user_id`), `address` (a
one-line address, kept as `address_line1`), `cf_<key>` custom fields, the contact's
`email` / `extra_email` (person_emails) and `company_name` (a link, resolved by the
planner), and `import_note` (a note "Importerade uppgifter").
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Literal
from uuid import UUID

from crm.kunder import companies, deals, people
from crm.kunder.custom_fields import PREFIX as CUSTOM_PREFIX
from crm.tenant.tx import Connection

RecordType = Literal["company", "person", "deal"]

RECORD_TYPE: dict[str, RecordType] = {"company": "company", "contact": "person", "deal": "deal"}
TABLES: dict[RecordType, str] = {"company": "companies", "person": "people", "deal": "deals"}

SERVICE_FIELDS: dict[str, frozenset[str]] = {
    "company": frozenset(companies.EDITABLE),
    "contact": frozenset(people.EDITABLE),
    "deal": frozenset(deals.EDITABLE),
}
# Staged field → the service's field.
RENAMED = {"owner": "owner_user_id", "address": "address_line1"}
_ID_COLUMNS = ("stage_id", "company_id", "primary_contact_id", "pipeline_id", "owner_user_id")


@dataclass
class Current:
    """An existing record: its row as stored, its values keyed like staged fields, and a
    contact's live addresses (primary first)."""

    row: dict[str, Any]
    values: dict[str, Any]
    emails: list[str] = field(default_factory=list)

    @property
    def deleted(self) -> bool:
        return self.row.get("deleted_at") is not None


async def current_record(
    conn: Connection, org_id: UUID, record_type: RecordType, record_id: UUID
) -> Current | None:
    """The record in the organization (deleted ones too), or None."""
    cur = await conn.execute(
        f"select * from {TABLES[record_type]}"  # noqa: S608 - fixed table names
        " where organization_id = %s and id = %s",
        (org_id, record_id),
    )
    record = await cur.fetchone()
    if record is None:
        return None
    row = dict(record)
    values: dict[str, Any] = dict(row)
    for column in _ID_COLUMNS:
        if values.get(column) is not None:
            values[column] = str(values[column])
    values["owner"] = values.get("owner_user_id")
    values["address"] = values.get("address_line1")
    for key, value in (row.get("custom_fields") or {}).items():
        values[f"{CUSTOM_PREFIX}{key}"] = value
    emails: list[str] = []
    if record_type == "person":
        cur = await conn.execute(
            "select email from person_emails where organization_id = %s and person_id = %s"
            " and deleted_at is null order by is_primary desc, created_at, id",
            (org_id, record_id),
        )
        emails = [r["email"] for r in await cur.fetchall()]
    return Current(row, values, emails)


def service_field(entity: str, staged: str) -> str | None:
    """The service's name of a staged field, or None when it is not a record field."""
    if staged.startswith(CUSTOM_PREFIX):
        return staged
    name = RENAMED.get(staged, staged)
    return name if name in SERVICE_FIELDS[entity] else None


def service_values(entity: str, staged: Mapping[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """(standard fields, custom fields) of staged values for a service's create."""
    standard: dict[str, Any] = {}
    custom: dict[str, Any] = {}
    for name, value in staged.items():
        target = service_field(entity, name)
        if target is None or value is None or value == "":
            continue
        if target.startswith(CUSTOM_PREFIX):
            custom[target] = value
        else:
            standard.setdefault(target, value)
    return standard, custom


def stored_value(current: Current, staged: str) -> Any:
    """The record's stored value of a staged field (the `expected` of an inline edit)."""
    if staged.startswith(CUSTOM_PREFIX):
        return (current.row.get("custom_fields") or {}).get(staged[len(CUSTOM_PREFIX) :])
    return current.row.get(RENAMED.get(staged, staged))
