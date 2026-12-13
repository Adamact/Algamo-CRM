"""The outreach batch and its items (#144) in the registry: history labels. The rendered
text of an item is not part of the history; the member's overrides are."""

from crm.entities.registry import REGISTRY, EntityType, FieldSpec

BATCH = "outreach_batch"
ITEM = "outreach_batch_item"

BATCH_STATUSES = (
    "preview",
    "queued",
    "running",
    "completed",
    "completed_with_errors",
    "cancelled",
)
ITEM_STATUSES = ("pending", "creating", "created", "failed", "skipped")
SKIP_REASONS = (
    "no_email",
    "do_not_contact",
    "not_interested",
    "suppressed",
    "deleted",
    "duplicate_in_batch",
    "open_draft_exists",
    "missing_variable",
    "excluded_by_user",
    "cancelled",
)

_B = "fields.outreach_batch"
_I = "fields.outreach_batch_item"

OUTREACH_BATCH = REGISTRY.register(
    EntityType(
        entity_type=BATCH,
        table="outreach_batches",
        label_key="entities.outreach_batch",
        display_sql="name",
        href_template="/o/{org_slug}/utskick/{id}",
        fields={
            "name": FieldSpec(f"{_B}.name", "text"),
            "status": FieldSpec(f"{_B}.status", "select", BATCH_STATUSES),
        },
    )
)

OUTREACH_BATCH_ITEM = REGISTRY.register(
    EntityType(
        entity_type=ITEM,
        table="outreach_batch_items",
        label_key="entities.outreach_batch_item",
        display_sql="to_email",
        # An item has no page of its own; the batch's report shows it.
        href_template="/o/{org_slug}/utskick",
        fields={
            "status": FieldSpec(f"{_I}.status", "select", ITEM_STATUSES),
            "skip_reason": FieldSpec(f"{_I}.skip_reason", "select", SKIP_REASONS),
            "excluded": FieldSpec(f"{_I}.excluded", "text"),
            "subject_override": FieldSpec(f"{_I}.subject_override", "text"),
            "body_override": FieldSpec(f"{_I}.body_override", "longtext"),
            "error": FieldSpec(f"{_I}.error", "text"),
        },
    )
)
