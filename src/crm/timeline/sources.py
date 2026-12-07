"""Timeline sources besides the field history: notes, emails, outreach, follow-ups …

Each epic registers a loader for its item kind:

    async def load_notes(query: SourceQuery) -> list[TimelineItem]:
        ...  # items of this record older than query.before (if set), newest first,
             # at most query.limit, read in query.conn (org transaction, RLS applies)

    register_timeline_source("note", load_notes)

and a renderer for the kind on the frontend (`registerTimelineRenderer`). Items of all
sources share one shape and are interleaved by time.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from uuid import UUID

import psycopg
from psycopg.rows import DictRow

Connection = psycopg.AsyncConnection[DictRow]
# (occurred_at, id): the timeline is ordered by it, newest first, and pages by it.
CursorKey = tuple[datetime, UUID]


@dataclass(frozen=True)
class TimelineItem:
    kind: str
    id: UUID
    occurred_at: datetime
    actor_type: str
    actor_user_id: UUID | None
    source: str
    payload: dict[str, Any] = field(default_factory=dict)
    # Pagination key; defaults to (occurred_at, id). A merged history group uses its oldest
    # raw event, so no event of it is ever returned again on the next page.
    sort_key: CursorKey | None = None

    @property
    def key(self) -> CursorKey:
        return self.sort_key or (self.occurred_at, self.id)


@dataclass(frozen=True)
class SourceQuery:
    conn: Connection
    organization_id: UUID
    entity_type: str
    entity_id: UUID
    before: CursorKey | None
    limit: int
    # Who reads the timeline: sources that show per-user content (synced email, #80)
    # redact for them. None: a reader who owns nothing.
    viewer_user_id: UUID | None = None


Loader = Callable[[SourceQuery], Awaitable[list[TimelineItem]]]

SOURCES: dict[str, Loader] = {}


class SourceError(ValueError):
    """An invalid or duplicate timeline source."""


def register_timeline_source(kind: str, loader: Loader) -> Callable[[], None]:
    """Add a source; returns the function that removes it again (tests)."""
    if kind == "history":
        raise SourceError("'history' is the built-in field history")
    if kind in SOURCES:
        raise SourceError(f"timeline source {kind!r} is already registered")
    SOURCES[kind] = loader

    def unregister() -> None:
        SOURCES.pop(kind, None)

    return unregister
