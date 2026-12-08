"""The staged rows the import planner (#59) works on, and what it decides for each.

`Row` is one staged row as loaded: its validation issues only (the planner's own issues
of an earlier run are dropped) and its values without the planner's links. `Plan` is the
outcome for one row; crm.imports.planner writes it back to the staging columns
`planned_action`, `match_record_id`, `match_reason`, `values` (links) and `issues`.
"""

from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from crm.imports.staging import status_of

ENTITY_ORDER = {"company": 0, "contact": 1, "deal": 2}

# Links the planner adds to `values` (#59) so the commit (#60) can find what an earlier
# row of the batch created: a `*_group_key` names that row's `group_key`, an `*_id` an
# existing record.
LINK_KEYS = ("company_group_key", "company_id", "contact_group_key", "contact_id")

# Every issue the planner adds carries this flag, so a new run can drop the old ones.
PLAN_FLAG = "plan"

ACTIONS = ("create", "update", "restore_and_update", "skip")
# The actions a user can choose in "Åtgärd" (#59): `auto` hands the row back to the planner.
OVERRIDES = ("create", "update", "skip", "auto")

STUB_PREFIX = "stub:"


def plan_issue(code: str, severity: str, field: str = "", **params: Any) -> dict[str, Any]:
    """An issue found by the planner (`severity` `error`, `warning` or `info`)."""
    return {"field": field, "code": code, "severity": severity, "params": params, PLAN_FLAG: True}


def is_plan_issue(issue: dict[str, Any]) -> bool:
    return bool(issue.get(PLAN_FLAG))


@dataclass
class Row:
    id: UUID
    source_id: UUID
    position: int
    file_name: str
    sheet_name: str | None
    number: int
    entity: str
    group_key: str
    values: dict[str, Any]
    issues: list[dict[str, Any]]
    excluded: bool = False
    override_action: str | None = None
    override_record: UUID | None = None

    @property
    def committable(self) -> bool:
        """Neither excluded nor with a validation error: the planner plans it."""
        return not self.excluded and status_of(self.issues) != "error"

    @property
    def overridden(self) -> bool:
        return self.override_action is not None

    @property
    def order(self) -> tuple[int, int, int]:
        return (self.position, self.number, ENTITY_ORDER.get(self.entity, 9))

    def where(self) -> dict[str, Any]:
        """Where the row is, for a message ("Dubblett av rad 12"); the frontend formats
        it (R5)."""
        return {"row": self.number, "file": self.file_name, "sheet": self.sheet_name}


@dataclass
class Plan:
    action: str | None = None
    record_id: UUID | None = None
    reason: str | None = None
    links: dict[str, str] = field(default_factory=dict)
    issues: list[dict[str, Any]] = field(default_factory=list)

    def add(self, code: str, severity: str, field: str = "", **params: Any) -> None:
        self.issues.append(plan_issue(code, severity, field, **params))


@dataclass
class Stub:
    """A company the planner creates for contacts whose "Företag" matched nothing
    ("Skapa saknade kunder automatiskt"): one per normalized name."""

    group_key: str
    source_id: UUID
    number: int
    values: dict[str, Any]
