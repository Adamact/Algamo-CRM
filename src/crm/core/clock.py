"""The application's clock. Use `clock.now()` / `clock.today()` instead of `datetime.now()`.

Tests freeze time with `clock.freeze(...)`, which matters for follow-up timers and DST:

    with clock.freeze(datetime(2026, 10, 25, 0, 30, tzinfo=UTC)):
        clock.now()    # 2026-10-25 00:30 UTC (02:30 CEST in Stockholm)
        clock.today()  # date(2026, 10, 25) in Europe/Stockholm
"""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime, tzinfo
from zoneinfo import ZoneInfo

STOCKHOLM = ZoneInfo("Europe/Stockholm")

_frozen: datetime | None = None


def now() -> datetime:
    """Current time as an aware UTC datetime (or the frozen time in tests)."""
    if _frozen is not None:
        return _frozen
    return datetime.now(UTC)


def today(tz: tzinfo = STOCKHOLM) -> date:
    """Today's date in `tz` (Swedish calendar day by default)."""
    return now().astimezone(tz).date()


@contextmanager
def freeze(at: datetime) -> Iterator[datetime]:
    """Freeze `now()` at `at` (must be timezone-aware) for the duration of the block."""
    global _frozen
    if at.tzinfo is None or at.utcoffset() is None:
        raise ValueError("clock.freeze() needs a timezone-aware datetime")
    previous = _frozen
    _frozen = at.astimezone(UTC)
    try:
        yield _frozen
    finally:
        _frozen = previous
