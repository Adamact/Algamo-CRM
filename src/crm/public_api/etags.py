"""Record versions for the public API (#136): `ETag` on reads and writes, `If-Match` on
PATCH and DELETE (412 `precondition_failed` when the record changed since).

The version is the record's `updated_at` in microseconds since 1970, as a strong ETag:
every save moves `updated_at` (the tables' set_updated_at trigger), and the app's own
forms use the same column as their concurrency token (`expected_updated_at`).
"""

from datetime import UTC, datetime, timedelta

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def etag(updated_at: datetime) -> str:
    """The record's version as a strong ETag: `"1765450000123456"`."""
    return f'"{(updated_at - _EPOCH) // timedelta(microseconds=1)}"'


def matches(if_match: str, current: str) -> bool:
    """Whether an `If-Match` header names the current version (`*` matches any)."""
    tags = [tag.strip() for tag in if_match.split(",")]
    return "*" in tags or current in tags or f"W/{current}" in tags
