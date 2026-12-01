"""task_due_bucket and the org-local date (#41), around midnight Europe/Stockholm."""

from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

import pytest

from crm.kunder.task_entity import local_date, task_due_bucket

STOCKHOLM = ZoneInfo("Europe/Stockholm")


@pytest.mark.parametrize(
    ("instant", "expected"),
    [
        # Winter (CET, UTC+1): midnight is 23:00 UTC.
        (datetime(2027, 1, 14, 22, 59, 59, tzinfo=UTC), date(2027, 1, 14)),
        (datetime(2027, 1, 14, 23, 0, tzinfo=UTC), date(2027, 1, 15)),
        # The DST night 2027-03-28: 02:00 CET jumps to 03:00 CEST.
        (datetime(2027, 3, 27, 22, 59, 59, tzinfo=UTC), date(2027, 3, 27)),
        (datetime(2027, 3, 27, 23, 0, tzinfo=UTC), date(2027, 3, 28)),
        (datetime(2027, 3, 28, 0, 59, 59, tzinfo=UTC), date(2027, 3, 28)),
        (datetime(2027, 3, 28, 1, 0, tzinfo=UTC), date(2027, 3, 28)),
        # Summer (CEST, UTC+2): midnight is 22:00 UTC.
        (datetime(2027, 3, 28, 21, 59, 59, tzinfo=UTC), date(2027, 3, 28)),
        (datetime(2027, 3, 28, 22, 0, tzinfo=UTC), date(2027, 3, 29)),
    ],
)
def test_local_date_follows_stockholm_midnight(instant: datetime, expected: date) -> None:
    assert local_date(instant, STOCKHOLM) == expected


def test_buckets_around_midnight_on_the_dst_night() -> None:
    task = {"due_date": date(2027, 3, 28), "status": "todo"}
    before = local_date(datetime(2027, 3, 27, 22, 59, tzinfo=UTC), STOCKHOLM)
    after = local_date(datetime(2027, 3, 27, 23, 0, tzinfo=UTC), STOCKHOLM)
    next_day = local_date(datetime(2027, 3, 28, 22, 0, tzinfo=UTC), STOCKHOLM)

    assert task_due_bucket(task, before) == "upcoming"
    assert task_due_bucket(task, after) == "today"
    assert task_due_bucket(task, next_day) == "overdue"


def test_done_tasks_are_never_overdue_and_no_date_is_its_own_bucket() -> None:
    today = date(2027, 3, 28)
    assert task_due_bucket({"due_date": date(2027, 3, 1), "status": "done"}, today) == "upcoming"
    assert task_due_bucket({"due_date": "2027-03-27", "status": "in_progress"}, today) == "overdue"
    assert task_due_bucket({"due_date": None, "status": "todo"}, today) == "no_date"
