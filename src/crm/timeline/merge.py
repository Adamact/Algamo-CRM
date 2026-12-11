"""Display merge of `record_events` rows into timeline groups (pure, no I/O).

1. Rows of one transaction (`tx_id`) form one change set: the fields of one save.
2. Walking from the newest change set back, consecutive `updated` change sets with the
   same actor (type and user) and source are merged while they lie within 10 minutes of
   the group's newest change. The window is anchored at the newest change, so a page of
   the newest groups never depends on older history.
3. Per field the earliest old value and the latest new value are kept; fields whose net
   change is zero are hidden, and a group with no visible field is dropped.

Raw rows are never changed (R4): this only shapes what the timeline shows.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

MERGE_WINDOW = timedelta(minutes=10)


@dataclass(frozen=True)
class RawEvent:
    id: UUID
    occurred_at: datetime
    action: str
    field: str | None
    old_value: Any
    new_value: Any
    actor_type: str
    actor_user_id: UUID | None
    source: str
    tx_id: int
    # What caused it (#60): the import batch, and e.g. its file and row.
    source_ref: str | None = None
    source_detail: Any = None

    @classmethod
    def from_row(cls, row: Mapping[str, Any]) -> "RawEvent":
        return cls(**{name: row[name] for name in cls.__dataclass_fields__ if name in row})


@dataclass(frozen=True)
class FieldChange:
    field: str
    old: Any
    new: Any


@dataclass
class HistoryGroup:
    action: str
    actor_type: str
    actor_user_id: UUID | None
    source: str
    source_ref: str | None
    source_detail: Any
    # Newest and oldest raw event of the group: display time and pagination key.
    newest_at: datetime
    oldest_at: datetime
    oldest_id: UUID
    changes: list[FieldChange] = field(default_factory=list)
    # The created snapshot (action `created`), for later renderers.
    snapshot: Any = None
    event_ids: list[UUID] = field(default_factory=list)

    @property
    def key(self) -> tuple[datetime, UUID]:
        return (self.oldest_at, self.oldest_id)


@dataclass
class _ChangeSet:
    action: str
    actor_type: str
    actor_user_id: UUID | None
    source: str
    source_ref: str | None
    source_detail: Any
    newest: tuple[datetime, UUID]
    oldest: tuple[datetime, UUID]
    # field -> (old, new) for this transaction
    fields: dict[str, tuple[Any, Any]] = field(default_factory=dict)
    snapshot: Any = None
    event_ids: list[UUID] = field(default_factory=list)


def _redacted(value: Any) -> bool:
    # GDPR redaction (#19) replaces both values with {"redacted": true}: equal, but a real
    # change that must stay visible as "[Raderat enligt GDPR]".
    return isinstance(value, dict) and value.get("redacted") is True


def _change_sets(rows: Sequence[RawEvent]) -> list[_ChangeSet]:
    sets: dict[tuple[int, str], _ChangeSet] = {}
    for row in rows:
        key = (row.tx_id, row.action)
        stamp = (row.occurred_at, row.id)
        cs = sets.get(key)
        if cs is None:
            cs = sets[key] = _ChangeSet(
                row.action,
                row.actor_type,
                row.actor_user_id,
                row.source,
                row.source_ref,
                row.source_detail,
                stamp,
                stamp,
            )
        cs.newest = max(cs.newest, stamp)
        cs.oldest = min(cs.oldest, stamp)
        cs.event_ids.append(row.id)
        if row.action == "updated" and row.field is not None:
            cs.fields[row.field] = (row.old_value, row.new_value)
        elif row.action == "created":
            cs.snapshot = row.new_value
    return sorted(sets.values(), key=lambda cs: cs.newest, reverse=True)


def _mergeable(group: HistoryGroup, cs: _ChangeSet) -> bool:
    return (
        group.action == "updated"
        and cs.action == "updated"
        and cs.actor_type == group.actor_type
        and cs.actor_user_id == group.actor_user_id
        and cs.source == group.source
        and cs.source_ref == group.source_ref
        and group.newest_at - cs.oldest[0] <= MERGE_WINDOW
    )


def merge_events(rows: Sequence[RawEvent], field_order: Sequence[str] = ()) -> list[HistoryGroup]:
    """Timeline groups, newest first. `field_order` orders the changed fields (the
    registry's order); other fields follow alphabetically."""
    groups: list[HistoryGroup] = []
    pending: dict[int, dict[str, tuple[Any, Any]]] = {}  # id(group) -> field -> (old, new)
    for cs in _change_sets(rows):
        group = groups[-1] if groups else None
        if group is not None and _mergeable(group, cs):
            fields = pending[id(group)]
            for name, (old, new) in cs.fields.items():
                # Walking back in time: an older change set supplies the earliest old.
                fields[name] = (old, fields[name][1]) if name in fields else (old, new)
            group.oldest_at, group.oldest_id = min((group.oldest_at, group.oldest_id), cs.oldest)
            group.event_ids.extend(cs.event_ids)
            continue
        group = HistoryGroup(
            action=cs.action,
            actor_type=cs.actor_type,
            actor_user_id=cs.actor_user_id,
            source=cs.source,
            source_ref=cs.source_ref,
            source_detail=cs.source_detail,
            newest_at=cs.newest[0],
            oldest_at=cs.oldest[0],
            oldest_id=cs.oldest[1],
            snapshot=cs.snapshot,
            event_ids=list(cs.event_ids),
        )
        pending[id(group)] = dict(cs.fields)
        groups.append(group)

    rank = {name: index for index, name in enumerate(field_order)}

    def order(name: str) -> tuple[int, str]:
        return (rank.get(name.split(".", 1)[0], len(rank)), name)

    result: list[HistoryGroup] = []
    for group in groups:
        fields = pending[id(group)]
        group.changes = [
            FieldChange(name, old, new)
            for name, (old, new) in sorted(fields.items(), key=lambda item: order(item[0]))
            if old != new or _redacted(old) or _redacted(new)
        ]
        if group.action == "updated" and not group.changes:
            continue  # every change was undone within the group
        result.append(group)
    return result
