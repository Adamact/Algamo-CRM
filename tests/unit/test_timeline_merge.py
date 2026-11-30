import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from crm.timeline.merge import RawEvent, merge_events

T0 = datetime(2026, 11, 30, 9, 0, tzinfo=UTC)
ANNA = uuid.UUID("00000000-0000-4000-8000-00000000a11a")
BO = uuid.UUID("00000000-0000-4000-8000-0000000000b0")
_tx = iter(range(1, 10_000))


def ev(
    minutes: float,
    action: str = "updated",
    field: str | None = None,
    old: Any = None,
    new: Any = None,
    *,
    actor: uuid.UUID | None = ANNA,
    actor_type: str = "user",
    source: str = "ui",
    tx: int | None = None,
) -> RawEvent:
    return RawEvent(
        id=uuid.uuid4(),
        occurred_at=T0 + timedelta(minutes=minutes),
        action=action,
        field=field,
        old_value=old,
        new_value=new,
        actor_type=actor_type,
        actor_user_id=actor,
        source=source,
        tx_id=tx if tx is not None else next(_tx),
    )


def newest_first(*events: RawEvent) -> list[RawEvent]:
    return sorted(events, key=lambda e: (e.occurred_at, e.id), reverse=True)


def test_the_acceptance_sequence_gives_five_items() -> None:
    rows = newest_first(
        ev(0, "created", new={"name": "Exempel"}),
        ev(1, field="stage", old="lead", new="demo"),
        ev(6, field="stage", old="demo", new="offert"),
        ev(21, field="amount", old=None, new=12500),
        ev(25, "deleted"),
        ev(30, "restored"),
    )

    groups = merge_events(rows)

    assert [g.action for g in groups] == ["restored", "deleted", "updated", "updated", "created"]
    merged = groups[3]
    assert [(c.field, c.old, c.new) for c in merged.changes] == [("stage", "lead", "offert")]
    assert merged.newest_at == T0 + timedelta(minutes=6)
    assert merged.oldest_at == T0 + timedelta(minutes=1)
    assert len(merged.event_ids) == 2


def test_one_transaction_is_one_change_set() -> None:
    groups = merge_events(
        newest_first(
            ev(0, field="stage", old="a", new="b", tx=7),
            ev(0, field="amount", old=1, new=2, tx=7),
            ev(0, field="owner", old=None, new=str(BO), tx=7),
        ),
        field_order=["owner", "stage"],
    )
    assert len(groups) == 1
    assert [c.field for c in groups[0].changes] == ["owner", "stage", "amount"]


def test_the_window_is_anchored_at_the_newest_change() -> None:
    # 0, 6, 12 minutes: 12 - 0 > 10, so the oldest change starts its own group even though
    # each step is only 6 minutes.
    groups = merge_events(
        newest_first(
            ev(0, field="a", old=0, new=1),
            ev(6, field="a", old=1, new=2),
            ev(12, field="a", old=2, new=3),
        )
    )
    assert [[(c.old, c.new) for c in g.changes] for g in groups] == [[(1, 3)], [(0, 1)]]


def test_exactly_ten_minutes_still_merges() -> None:
    groups = merge_events(
        newest_first(ev(0, field="a", old=0, new=1), ev(10, field="a", old=1, new=2))
    )
    assert len(groups) == 1


def test_different_actor_or_source_is_not_merged() -> None:
    groups = merge_events(
        newest_first(
            ev(0, field="a", old=0, new=1),
            ev(1, field="a", old=1, new=2, actor=BO),
            ev(2, field="a", old=2, new=3, actor=BO, source="import"),
            ev(3, field="a", old=3, new=4, actor=None, actor_type="system", source="system"),
        )
    )
    assert len(groups) == 4


def test_a_create_or_delete_between_updates_breaks_the_group() -> None:
    groups = merge_events(
        newest_first(
            ev(0, field="a", old=0, new=1),
            ev(1, "deleted"),
            ev(2, "restored"),
            ev(3, field="a", old=1, new=2),
        )
    )
    assert [g.action for g in groups] == ["updated", "restored", "deleted", "updated"]


def test_net_zero_fields_are_hidden_and_empty_groups_dropped() -> None:
    groups = merge_events(
        newest_first(
            ev(0, field="stage", old="lead", new="demo"),
            ev(1, field="amount", old=100, new=200),
            ev(2, field="stage", old="demo", new="lead"),
        )
    )
    assert [(c.field, c.old, c.new) for c in groups[0].changes] == [("amount", 100, 200)]

    undone = merge_events(
        newest_first(ev(0, field="a", old=1, new=2), ev(1, field="a", old=2, new=1))
    )
    assert undone == []


def test_raw_rows_are_not_changed() -> None:
    rows = newest_first(ev(0, field="a", old=0, new=1), ev(1, field="a", old=1, new=2))
    before = list(rows)
    merge_events(rows)
    assert rows == before


def test_identical_timestamps_are_ordered_by_id() -> None:
    a, b = ev(5, "deleted"), ev(5, "restored")
    groups = merge_events(newest_first(a, b))
    newer, older = sorted([a, b], key=lambda e: e.id, reverse=True)
    assert [g.oldest_id for g in groups] == [newer.id, older.id]


def test_created_keeps_the_snapshot() -> None:
    groups = merge_events([ev(0, "created", new={"name": "Exempel"})])
    assert groups[0].snapshot == {"name": "Exempel"}
    assert groups[0].changes == []


def test_redacted_changes_stay_visible() -> None:
    redacted = {"redacted": True}
    groups = merge_events([ev(0, field="name", old=redacted, new=redacted)])
    assert [(c.field, c.old, c.new) for c in groups[0].changes] == [("name", redacted, redacted)]
