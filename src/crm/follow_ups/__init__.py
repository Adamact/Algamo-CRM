"""Follow-up rules per organization (#86) and the follow-up engine (#87).

Importing the package registers the settings entities, their timeline child events and
the default settings rows for new organizations (crm.follow_ups.entities), and the
follow-up and outreach-event entities with their handover and merge rules
(crm.follow_ups.ownership), and the timeline source of #88 (crm.follow_ups.timeline).
The engine itself is crm.follow_ups.engine.
"""

from crm.follow_ups import entities, ownership, timeline

__all__ = ["entities", "ownership", "timeline"]
