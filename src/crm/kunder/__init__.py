"""Shared Kunder building blocks (#35): per-org select options, tags, per-field edit
conflicts, child events on a parent's timeline and template seeding.

Conventions for every Kunder table: docs/architecture/kunder.md.

Importing the package registers the `child` timeline source and the template seeding
hook for new organizations (#28).
"""

from crm.kunder import (
    company_entity,
    custom_fields,
    deal_entity,
    favorites,
    note_entity,
    obligations,
    person_entity,
    pipeline_templates,
    quote_templates,
    quote_tiers,
    quotes,
    sponsorship,
    task_entity,
    templates,
    timeline_children,
    views,
)

__all__ = [
    "company_entity",
    "custom_fields",
    "deal_entity",
    "favorites",
    "note_entity",
    "obligations",
    "person_entity",
    "pipeline_templates",
    "quote_templates",
    "quote_tiers",
    "quotes",
    "sponsorship",
    "task_entity",
    "templates",
    "timeline_children",
    "views",
]
