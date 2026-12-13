"""Follow-ups and outreach events in the registries (#87).

- Entity `follow_up`: ownable on `owner_user_id`, open rows only, so the Överlämning (#31)
  hands a leaving member's open follow-ups to a successor; closed ones stay with whoever
  handled them. Its field history is written by the trigger of migration 0047.
- Entity `outreach_event`: history labels for voiding.
- Merges (#62): a merged contact's events are re-pointed, and its follow-ups go through
  `reassign_follow_ups`, which keeps at most one open automatic follow-up per contact.
"""

from typing import Any
from uuid import UUID

from crm.entities.registry import REGISTRY, EntityType, FieldSpec, Ownable
from crm.follow_ups import engine
from crm.merge.registry import Relation, register_relation
from crm.tenant.context import OrgContext
from crm.tenant.tx import Connection

KINDS = ("no_reply", "final_review", "manual", "quote_expiry")
STATUSES = ("open", "done", "replied", "skipped", "cancelled")
RESOLUTIONS = (
    "sent",
    "manual_done",
    "replied",
    "skipped",
    "stage_reached",
    "do_not_contact",
    "closed_no_reply",
    "cancelled_by_user",
    "quote_closed",
    "meeting_booked",
)
EVENT_TYPES = ("sent", "received", "reply", "auto_reply", "bounce")
CHANNELS = ("email", "phone", "linkedin", "other")

_F = "fields.follow_up"
_E = "fields.outreach_event"

FOLLOW_UP = REGISTRY.register(
    EntityType(
        entity_type="follow_up",
        table="follow_ups",
        label_key="entities.follow_up",
        display_sql="kind",
        # The queue page is #90; until then a follow-up has no page of its own.
        href_template="/o/{org_slug}/uppfoljning",
        fields={
            "contact_id": FieldSpec(f"{_F}.contact", "relation", relation_to="person"),
            "company_id": FieldSpec(f"{_F}.company", "relation", relation_to="company"),
            "deal_id": FieldSpec(f"{_F}.deal", "relation", relation_to="deal"),
            "kind": FieldSpec(f"{_F}.kind", "select", KINDS),
            "attempt_number": FieldSpec(f"{_F}.attempt_number", "text"),
            "due_date": FieldSpec(f"{_F}.due_date", "date"),
            "original_due_date": FieldSpec(f"{_F}.original_due_date", "date"),
            "status": FieldSpec(f"{_F}.status", "select", STATUSES),
            "resolution": FieldSpec(f"{_F}.resolution", "select", RESOLUTIONS),
            "manually_rescheduled": FieldSpec(f"{_F}.manually_rescheduled", "boolean"),
            "needs_recompute": FieldSpec(f"{_F}.needs_recompute", "boolean"),
            "recompute_batch_id": FieldSpec(f"{_F}.recompute_batch_id", "text"),
            "snooze_count": FieldSpec(f"{_F}.snooze_count", "text"),
            "last_signal": FieldSpec(f"{_F}.last_signal", "select", ("auto_reply", "bounce")),
            "last_signal_at": FieldSpec(f"{_F}.last_signal_at", "date"),
            "note": FieldSpec(f"{_F}.note", "longtext"),
            "resolution_note": FieldSpec(f"{_F}.resolution_note", "longtext"),
            "completed_at": FieldSpec(f"{_F}.completed_at", "date"),
            "completed_by_user_id": FieldSpec(f"{_F}.completed_by", "user"),
        },
        ownable=Ownable("owner_user_id", handover_condition="status = 'open'"),
        soft_deletable=True,
    )
)

OUTREACH_EVENT = REGISTRY.register(
    EntityType(
        entity_type="outreach_event",
        table="outreach_events",
        label_key="entities.outreach_event",
        display_sql="type",
        href_template="/o/{org_slug}/people",
        fields={
            "type": FieldSpec(f"{_E}.type", "select", EVENT_TYPES),
            "channel": FieldSpec(f"{_E}.channel", "select", CHANNELS),
            "occurred_at": FieldSpec(f"{_E}.occurred_at", "date"),
            "voided_at": FieldSpec(f"{_E}.voided_at", "date"),
            "voided_by_user_id": FieldSpec(f"{_E}.voided_by", "user"),
            "void_reason": FieldSpec(f"{_E}.void_reason", "text"),
        },
    )
)


async def _merge_follow_ups(
    conn: Connection, ctx: OrgContext, relation: Relation, survivor: UUID, merged: UUID
) -> list[dict[str, Any]]:
    return await engine.reassign_follow_ups(conn, ctx.org.id, merged, survivor, ctx.user.id)


async def _unmerge_follow_ups(
    conn: Connection, ctx: OrgContext, relation: Relation, survivor: UUID, merged: UUID
) -> list[dict[str, Any]]:
    """The undo re-points the rows the merge logged; a follow-up the merge cancelled as
    the second open one stays cancelled."""
    return []


for _relation in (
    Relation(
        "follow_ups",
        "contact_id",
        "person",
        on_merge=_merge_follow_ups,
        on_unmerge=_unmerge_follow_ups,
    ),
    Relation("follow_ups", "company_id", "company"),
    Relation("outreach_events", "contact_id", "person", live_condition="voided_at is null"),
    Relation("outreach_events", "company_id", "company", live_condition="voided_at is null"),
):
    register_relation(_relation)
