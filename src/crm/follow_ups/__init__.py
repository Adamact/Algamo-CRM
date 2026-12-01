"""Follow-up rules per organization (#86); the follow-up engine is #87.

Importing the package registers the settings entities, their timeline child events and
the default settings rows for new organizations (crm.follow_ups.entities).
"""

from crm.follow_ups import entities

__all__ = ["entities"]
