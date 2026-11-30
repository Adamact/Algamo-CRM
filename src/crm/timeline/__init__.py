"""The record timeline (Historik, #22): merged field history plus registered sources.

    GET /api/o/{org_slug}/timeline/{entity_type}/{entity_id}?cursor=&limit=50

Other epics add item kinds with `register_timeline_source(kind, loader)` (sources.py)
and render them with `registerTimelineRenderer` on the frontend.
"""

from crm.timeline.sources import (
    SourceQuery,
    TimelineItem,
    register_timeline_source,
)

__all__ = ["SourceQuery", "TimelineItem", "register_timeline_source"]
