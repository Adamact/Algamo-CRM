"""The one place where an instant becomes a civil date in an organization's time zone."""

from datetime import date, datetime
from zoneinfo import ZoneInfo


def to_org_local_date(instant: datetime, tz_name: str) -> date:
    """The calendar date of `instant` in `tz_name` (e.g. "Europe/Stockholm").

    `2026-12-22T23:30Z` is already 23 December in Stockholm. A naive datetime raises
    ValueError: without a time zone the instant is ambiguous.
    """
    if not isinstance(instant, datetime):
        raise TypeError("instant must be a datetime")
    if instant.tzinfo is None or instant.utcoffset() is None:
        raise ValueError("instant must be timezone-aware")
    return instant.astimezone(ZoneInfo(tz_name)).date()
