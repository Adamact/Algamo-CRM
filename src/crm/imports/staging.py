"""From raw mapped cells to staged rows (#54): pure functions, no database.

The browser parses the file (#55) and sends, per source row, the cells of the columns it
kept: `{"row": 14, "cells": {"c3": "070-123 45 67", ...}}`. The source's
`column_mapping` (written by the mapping step, #57) says which entity and field each
column fills:

    {"version": 1, "columns": {"c3": {"entity": "contact", "field": "phone"}, ...}}

Columns without a mapping (or mapped to another shape's entity) are dropped here, so they
are never stored. Each source row becomes one staged row per entity of the source's
shape, tied together by `group_key`; the company and contact parts of a wider shape are
only staged when the row has a value for them.

Values are normalized and validated with the shared library (#53). `issues` holds the
issue codes per field; an issue with severity `error` also keeps the cell as typed
(`input`), so the review grid (#58) can show what to fix. Both are purged with the values
(crm.imports.retention).
"""

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from crm.imports.limits import PERSONAL_ID_SHARE
from crm.normalize.entities import RecordResult, validate_company, validate_contact, validate_deal
from crm.normalize.personal_id import looks_like_personal_id

ENTITIES: tuple[str, ...] = ("company", "contact", "deal")

# The entities a source row of each shape holds; the first one is always staged.
SHAPES: dict[str, tuple[str, ...]] = {
    "companies": ("company",),
    "contacts": ("contact",),
    "contacts_with_company": ("contact", "company"),
    "deals_with_company_contact": ("deal", "company", "contact"),
}

VALIDATORS: dict[str, Callable[[dict[str, Any]], RecordResult]] = {
    "company": validate_company,
    "contact": validate_contact,
    "deal": validate_deal,
}

MAX_CELL_LENGTH = 10_000


@dataclass(frozen=True)
class StagedRow:
    entity_type: str
    values: dict[str, Any]
    issues: list[dict[str, Any]]
    status: str


def mapped_columns(column_mapping: Mapping[str, Any], shape: str) -> dict[str, tuple[str, str]]:
    """`{column_key: (entity, field)}` for the columns that fill one of the shape's entities."""
    columns = column_mapping.get("columns") if isinstance(column_mapping, Mapping) else None
    if not isinstance(columns, Mapping):
        return {}
    allowed = SHAPES.get(shape, ())
    found: dict[str, tuple[str, str]] = {}
    for key, target in columns.items():
        if not isinstance(target, Mapping):
            continue
        entity, field = target.get("entity"), target.get("field")
        if entity in allowed and isinstance(field, str) and field:
            found[str(key)] = (str(entity), field)
    return found


def _empty(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def jsonable(value: Any) -> Any:
    """Normalized values as JSON: dates as ISO strings, decimals and ids as strings."""
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, Decimal | UUID):
        return str(value)
    if isinstance(value, Mapping):
        return {str(k): jsonable(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [jsonable(v) for v in value]
    return value


def status_of(issues: Iterable[Mapping[str, Any]]) -> str:
    severities = {issue.get("severity") for issue in issues}
    if "error" in severities:
        return "error"
    if "warning" in severities:
        return "warning"
    return "valid"


def validate(entity: str, raw: Mapping[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Normalized values and issue dicts for one entity's raw values."""
    result = VALIDATORS[entity](dict(raw))
    issues: list[dict[str, Any]] = []
    for field, found in result.issues.items():
        for issue in found:
            entry: dict[str, Any] = {
                "field": field,
                "code": issue.code,
                "severity": issue.severity,
                "params": jsonable(issue.params),
            }
            if issue.severity == "error" and field and not _empty(raw.get(field)):
                entry["input"] = str(raw[field])[:MAX_CELL_LENGTH]
            issues.append(entry)
    return jsonable(result.values), issues


def stage_row(
    shape: str, mapping: Mapping[str, tuple[str, str]], cells: Mapping[str, Any]
) -> list[StagedRow]:
    """The staged rows of one source row, primary entity first."""
    entities = SHAPES[shape]
    raw: dict[str, dict[str, Any]] = {entity: {} for entity in entities}
    for key, value in cells.items():
        target = mapping.get(str(key))
        if target is None or _empty(value):
            continue
        entity, field = target
        text = value if isinstance(value, str) else str(value)
        raw[entity][field] = text[:MAX_CELL_LENGTH]
    staged = []
    for index, entity in enumerate(entities):
        if index > 0 and not raw[entity]:
            continue
        values, issues = validate(entity, raw[entity])
        staged.append(StagedRow(entity, values, issues, status_of(issues)))
    return staged


def personal_id_column(
    rows: Sequence[Mapping[str, Any]],
    mapping: Mapping[str, tuple[str, str]],
    acknowledged: Iterable[str],
) -> str | None:
    """The first mapped column where at least 20 % of the non-empty values look like a
    personnummer and nobody has acknowledged it, or None."""
    skip = set(acknowledged)
    for key in sorted(mapping):
        if key in skip:
            continue
        values = [cells.get(key) for cells in rows]
        present = [v for v in values if not _empty(v)]
        if not present:
            continue
        hits = sum(1 for v in present if looks_like_personal_id(v))
        if hits and hits / len(present) >= PERSONAL_ID_SHARE:
            return key
    return None


def as_raw(entity: str, values: Mapping[str, Any]) -> dict[str, Any]:
    """Stored (normalized) values as input for `validate` again: a deal's amount goes
    back to text ("12500.00 SEK"), everything else validates as it is."""
    raw = dict(values)
    if entity == "deal" and "amount_minor" in raw:
        minor = raw.pop("amount_minor")
        currency = raw.pop("currency", None) or "SEK"
        if isinstance(minor, int):
            raw["amount"] = f"{minor // 100}.{minor % 100:02d} {currency}"
    return raw


def without_field_errors(
    entity: str, values: Mapping[str, Any], issues: Sequence[Mapping[str, Any]]
) -> tuple[dict[str, Any], list[dict[str, Any]]] | None:
    """ "Rensa ogiltiga värden": drop the invalid optional values (field errors whose field
    is not required) and validate again. None when the row has nothing to clear."""
    invalid = {
        str(issue["field"])
        for issue in issues
        if issue.get("severity") == "error"
        and issue.get("field")
        and issue.get("code") != "required_missing"
    }
    if not invalid:
        return None
    kept = {k: v for k, v in as_raw(entity, values).items() if k not in invalid}
    new_values, new_issues = validate(entity, kept)
    return new_values, new_issues
