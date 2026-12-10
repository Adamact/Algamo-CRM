"""What an import changes on an existing record (#59): the update policy and the diff.

The batch option `update_policy` is "Fyll bara i tomma fält" (`fill_empty`, the default)
or "Skriv över befintliga värden" (`overwrite`). Under both:

- an empty import cell never clears an existing value;
- a new email address is added as an extra address, and the primary address is never
  replaced;
- the import note (`import_note`) always becomes a new note.

`field_diff` is pure, so the diff endpoint, the dry run and the commit (#60) all decide
the same way.
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from crm.dedupe.match_keys import domain_key, org_number_key

Policy = Literal["fill_empty", "overwrite"]
POLICIES: tuple[Policy, ...] = ("fill_empty", "overwrite")
DEFAULT_POLICY: Policy = "fill_empty"

# Not record fields: planner links, the contact's "Företag" (a link, #59) and the import
# note, each handled on its own.
NOT_FIELDS = frozenset(
    {
        "company_group_key",
        "company_id",
        "contact_group_key",
        "contact_id",
        "company_name",
        "import_note",
    }
)
EMAIL_FIELDS = ("email", "extra_email")


@dataclass(frozen=True)
class FieldChange:
    field: str
    current: Any
    new: Any


def is_empty(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    if isinstance(value, list | tuple | set | dict):
        return len(value) == 0
    return False


def _same(field: str, a: Any, b: Any) -> bool:
    """The same value, apart from how it is written: an org.nr with or without the
    hyphen, a website with or without "https://www."."""
    if field == "org_number":
        key = org_number_key(a)
        return key is not None and key == org_number_key(b)
    if field in ("website_url", "domain"):
        key = domain_key(a)
        if key is not None and key == domain_key(b):
            return True
    if isinstance(a, str) and isinstance(b, str):
        return a.strip() == b.strip()
    return bool(a == b)


def same_field_value(field: str, a: Any, b: Any) -> bool:
    """`_same` for other modules: the undo (#61) compares a record with what was imported."""
    if is_empty(a) and is_empty(b):
        return True
    return _same(field, a, b)


def _emails(values: Iterable[Any]) -> list[str]:
    found: list[str] = []
    for value in values:
        items = value if isinstance(value, list | tuple) else [value]
        for item in items:
            if isinstance(item, str) and "@" in item:
                address = item.strip().lower()
                if address not in found:
                    found.append(address)
    return found


def field_diff(
    current: Mapping[str, Any],
    incoming: Mapping[str, Any],
    policy: Policy = DEFAULT_POLICY,
    *,
    current_emails: Sequence[str] = (),
) -> list[FieldChange]:
    """The changes `incoming` (a staged row's values) makes to a record whose values are
    `current`, field by field; unchanged fields are left out. A contact's addresses
    (`current_emails`, primary first) are compared as one `emails` change that only ever
    appends; an import note becomes `import_note` (always new)."""
    changes: list[FieldChange] = []
    for field, new in incoming.items():
        if field in NOT_FIELDS or field in EMAIL_FIELDS or is_empty(new):
            continue
        old = current.get(field)
        if is_empty(old) or (policy == "overwrite" and not _same(field, old, new)):
            changes.append(FieldChange(field, old, new))
    if any(field in incoming for field in EMAIL_FIELDS):
        existing = _emails(current_emails)
        added = [e for e in _emails(incoming.get(f) for f in EMAIL_FIELDS) if e not in existing]
        if added:
            changes.append(FieldChange("emails", existing, existing + added))
    note = incoming.get("import_note")
    if not is_empty(note):
        changes.append(FieldChange("import_note", None, note))
    return changes


def apply_diff(current: Mapping[str, Any], changes: Iterable[FieldChange]) -> dict[str, Any]:
    """`current` with the changes applied (notes and emails as their own keys)."""
    result = dict(current)
    for change in changes:
        result[change.field] = change.new
    return result
