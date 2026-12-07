"""Synced email and prepared drafts on record timelines (#80): timeline kind `email`.

Shown on Kontaktperson, Företag and Affär (which emails: crm.mail.repo.email_viewer
.record_scope), anchored at the real sent or received time, read through the viewer-scoped
layer so every member sees only what the mailbox owner shares. The payload is the item of
`list_for_viewer` (`type` "message" or "draft"); the frontend renders it through i18n.
Auto-replies and bounces found in a mailbox are shown here; the follow-up timeline shows
only those without a stored message (crm.follow_ups.timeline).
"""

from typing import Any
from uuid import UUID

from crm.mail.repo.email_viewer import RECORD_TYPES, list_for_viewer
from crm.timeline.sources import SourceQuery, TimelineItem, register_timeline_source

KIND = "email"


def _item(entry: dict[str, Any]) -> TimelineItem:
    payload = {k: v for k, v in entry.items() if k != "at"}
    actor: str | None
    if entry["type"] == "draft":
        actor, source = entry["user_id"], "ui"
    else:
        sender = entry.get("from") or {}
        actor = sender.get("member_user_id") if entry["direction"] == "outbound" else None
        source = "email-sync"
    return TimelineItem(
        kind=KIND,
        id=UUID(entry["id"]),
        occurred_at=entry["at"],
        actor_type="user" if actor else "system",
        actor_user_id=UUID(actor) if actor else None,
        source=source,
        payload=payload,
    )


async def load_email_entries(query: SourceQuery) -> list[TimelineItem]:
    if query.entity_type not in RECORD_TYPES:
        return []
    entries = await list_for_viewer(
        query.conn,
        query.organization_id,
        query.viewer_user_id,
        entity_type=query.entity_type,  # type: ignore[arg-type]
        entity_id=query.entity_id,
        before=query.before,
        limit=query.limit,
    )
    return [_item(entry) for entry in entries]


register_timeline_source(KIND, load_email_entries)
